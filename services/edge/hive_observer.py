#!/usr/bin/env python3
"""One edge observer: camera in, tracklets out over MQTT.

The edge does edge work and nothing more. It reports what it sees, where, and
when, and it never claims to know what something *is*. Identity is decided in
one place, centrally, because identity decided in many places is not identity —
that is the ten-private-worlds problem that stops robot fleets coordinating.

So this publishes observations with *local* tracklet ids, explicitly scoped to
this observer and explicitly disposable. `mac-builtin/t/7` is a promise about
continuity within one camera's view ("the blob in frame 100 is the blob from
frame 99"), which is information only the edge has. It is not a claim that
anyone else should recognise object 7.

Two rates, deliberately. Positions stream cheaply and often, because blur and
coarseness are fine when all you need is "something cup-shaped is over there".
Crops are evidence for identity work and are expensive, so they go only on
tracklet birth and on request.

    python observer.py --observer mac-builtin --camera 0

Every field below is what a real ESP32 or a Linux webcam will publish to the
same topic later. Nothing downstream should ever be able to tell which kind of
device produced it.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import platform
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import paho.mqtt.client as mqtt
from ultralytics import YOLO

from edge.hive_message_auth import load_signing_key, sign_payload
from edge.hive_mqtt import (
    SqliteOutbox,
    add_security_arguments,
    configure_commit_receipts,
    configure_security,
    default_outbox_path,
    stable_client_id,
)

# A small, legible subset. Fewer classes makes it possible to tell whether
# identity resolution is working; 80 classes of noise makes it impossible.
DEFAULT_CLASSES = ["cup", "bottle", "laptop", "cell phone", "book", "chair", "person"]
SAFE_OBSERVER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def now_iso() -> str:
    # Timestamp at capture, in UTC. Fusion is extremely sensitive to skew, and
    # stamping at ingest instead of capture manufactures phantom objects.
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def encode_crop(frame, box, pad: int = 8) -> str | None:
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = (int(v) for v in box)
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(width, x2 + pad), min(height, y2 + pad)
    if x2 <= x1 or y2 <= y1:
        return None
    ok, buffer = cv2.imencode(".jpg", frame[y1:y2, x1:x2], [cv2.IMWRITE_JPEG_QUALITY, 80])
    return base64.b64encode(buffer).decode() if ok else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observer", required=True, help="stable id for this device")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--broker", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    add_security_arguments(parser)
    parser.add_argument(
        "--outbox",
        type=Path,
        help="durable MQTT queue; defaults to the user state directory",
    )
    parser.add_argument(
        "--signing-key-file",
        type=Path,
        required=True,
        help="private HMAC key shared with the Lodge bridge (mode 0600)",
    )
    parser.add_argument("--fps", type=float, default=3.0, help="world model, not video")
    parser.add_argument(
        "--heartbeat-seconds",
        type=float,
        default=5.0,
        help="maximum silence between camera reports, including empty scenes",
    )
    # 0.4 is too high for a 640x480 webcam in domestic lighting. A real mug on
    # a real counter scored 0.33 and was silently dropped.
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument(
        "--warmup", type=int, default=30, help="frames to discard for auto-exposure"
    )
    parser.add_argument("--classes", nargs="*", default=DEFAULT_CLASSES)
    parser.add_argument("--seconds", type=float, default=0, help="0 runs until stopped")
    # Where this sensor is standing. The single most discriminating thing a
    # camera can say about what it sees: two same-class objects in different
    # places are different objects, and without this a laptop carried to
    # another room re-attaches to the objects it saw in the last one.
    parser.add_argument("--place", default=None, help="room or site this sensor watches")
    parser.add_argument("--latitude", type=float, default=None)
    parser.add_argument("--longitude", type=float, default=None)
    parser.add_argument("--device", default=None, help="hardware label; defaults to the host")
    # Opt-in, per observer. Co-visibility is only meaningful for a device
    # positioned so that "in frame together" means something; a camera pointed
    # down a corridor sees everyone with everyone. It never touches identity.
    parser.add_argument(
        "--relationships",
        action="store_true",
        help="also report which objects shared a frame (temporal edges only)",
    )
    args = parser.parse_args()
    if not SAFE_OBSERVER.fullmatch(args.observer):
        parser.error("--observer must be a 1-64 character MQTT-safe identifier")
    if (
        not all(math.isfinite(value) for value in (args.fps, args.heartbeat_seconds, args.seconds))
        or args.fps <= 0
        or args.heartbeat_seconds <= 0
        or args.seconds < 0
    ):
        parser.error("fps and heartbeat-seconds must be positive; seconds cannot be negative")
    try:
        signing_key = load_signing_key(args.signing_key_file)
    except ValueError as exc:
        parser.error(str(exc))

    model = YOLO("yolo11n.pt")
    wanted = {name for name in args.classes}
    ids = [i for i, name in model.names.items() if name in wanted] or None

    capture = cv2.VideoCapture(args.camera)
    if not capture.isOpened():
        print(f"camera {args.camera} would not open")
        return 2

    # Discard the first frames. Webcams auto-expose over roughly a second, so
    # frame one is near-black. Reading it gives you a dark image and a wrong
    # conclusion about the room: this exact mistake reported mean brightness
    # 10/255 for a normally lit space, and detected nothing.
    for _ in range(args.warmup):
        capture.read()
        time.sleep(0.03)

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=stable_client_id("hive-camera", args.observer),
        clean_session=False,
        protocol=mqtt.MQTTv311,
    )
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    try:
        configure_security(client, args)
    except ValueError as exc:
        parser.error(str(exc))
    topic = f"hive/obs/{args.observer}/tracklets"
    outbox = SqliteOutbox(args.outbox or default_outbox_path(args.observer))
    configure_commit_receipts(
        client,
        observer=args.observer,
        signing_key=signing_key,
        outbox=outbox,
    )
    client.connect_async(args.broker, args.port, 60)
    client.loop_start()

    device = args.device or f"{platform.system()} {platform.machine()} cam{args.camera}"
    detector = f"yolo11n/ultralytics conf={args.conf} tracker=bytetrack"

    seen: set[int] = set()
    # Frames each tracklet has been held for. A one-frame detection is far
    # weaker evidence than one held for two hundred, and only the edge knows.
    track_ages: dict[int, int] = {}
    interval = 1.0 / args.fps
    started = time.time()
    frames = 0
    queued = confirmed = 0
    last_reported = float("-inf")

    try:
        while True:
            # One retry per capture keeps an offline backlog from taking over
            # the live sensing loop. Subsequent frames continue FIFO recovery.
            confirmed += outbox.publish_pending(client, max_messages=1)
            ok, frame = capture.read()
            if not ok:
                time.sleep(interval)
                continue
            frames += 1

            # persist=True keeps ByteTrack's ids stable across frames. That is
            # precisely the local continuity the edge is responsible for.
            # bytetrack, not the ultralytics default. BoTSORT runs global
            # motion compensation over optical flow, which needs texture and
            # movement. Pointed at a static shelf it fails with "not enough
            # matching points", never confirms a track, and boxes.id stays
            # None -- so detections were consistently present and nothing was
            # ever published. ByteTrack has no GMC and tracks a still scene.
            results = model.track(
                frame,
                persist=True,
                conf=args.conf,
                classes=ids,
                tracker="bytetrack.yaml",
                verbose=False,
            )[0]

            tracklets = []
            if results.boxes is not None and results.boxes.id is not None:
                for box, track_id, cls, conf in zip(
                    results.boxes.xyxy.tolist(),
                    results.boxes.id.int().tolist(),
                    results.boxes.cls.int().tolist(),
                    results.boxes.conf.tolist(),
                ):
                    x1, y1, x2, y2 = box
                    entry = {
                        # Scoped and disposable on purpose. Nothing downstream
                        # may treat this as a global object identity.
                        "local_id": f"{args.observer}/t/{track_id}",
                        "class": model.names[cls],
                        "confidence": round(conf, 3),
                        "bbox": [round(v, 1) for v in box],
                        "center": [round((x1 + x2) / 2, 1), round((y1 + y2) / 2, 1)],
                        "area": round((x2 - x1) * (y2 - y1), 1),
                    }
                    track_ages[track_id] = track_ages.get(track_id, 0) + 1
                    entry["track_age_frames"] = track_ages[track_id]
                    # Touching the border means the object is partly outside
                    # the view, which explains a shrunken extent or a truncated
                    # crop that would otherwise read as the object changing.
                    entry["edge_contact"] = bool(
                        x1 <= 1 or y1 <= 1 or x2 >= frame.shape[1] - 1 or y2 >= frame.shape[0] - 1
                    )
                    if track_id not in seen:
                        seen.add(track_id)
                        crop = encode_crop(frame, box)
                        if crop:
                            # Evidence, sent once on birth rather than every
                            # frame. Identity adjudication is rare; position is
                            # constant.
                            entry["crop_jpeg_b64"] = crop
                    tracklets.append(entry)

            monotonic_now = time.monotonic()
            if tracklets or monotonic_now - last_reported >= args.heartbeat_seconds:
                message_id = str(uuid.uuid4())
                outbox_stats = outbox.stats()
                payload = sign_payload(
                    {
                        "message_id": message_id,
                        "observer": args.observer,
                        "captured_at": now_iso(),
                        "place": args.place,
                        "latitude": args.latitude,
                        "longitude": args.longitude,
                        "device": device,
                        "detector": detector,
                        "frame_width": frame.shape[1],
                        "frame_height": frame.shape[0],
                        # Mean luma. A weak detection in a dark room and a
                        # weak detection in a lit one mean different
                        # things, and only this separates them.
                        "brightness": round(float(frame.mean()), 1),
                        # This message is included even though it has not been
                        # enqueued yet. The values describe edge transport at
                        # capture time, not the bridge's present state.
                        "sensor_outbox_pending": outbox_stats.pending_count + 1,
                        "sensor_outbox_oldest_age_seconds": (
                            outbox_stats.oldest_age_seconds or 0.0
                        ),
                        "sensor_broker_connected": client.is_connected(),
                        "relationships": args.relationships,
                        "tracklets": tracklets,
                    },
                    signing_key,
                )
                outbox.enqueue(message_id, topic, json.dumps(payload))
                queued += 1
                last_reported = monotonic_now

            if args.seconds and (time.time() - started) >= args.seconds:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        capture.release()
        confirmed += outbox.publish_pending(client, max_messages=8)
        client.loop_stop()
        client.disconnect()
        pending_count = outbox.pending_count()
        outbox.close()

    elapsed = time.time() - started
    print(
        f"{args.observer}: {frames} frames, {queued} message(s) queued, "
        f"{confirmed} broker-confirmed attempt(s), "
        f"{pending_count} awaiting ontology commit, "
        f"{len(seen)} tracklets, {elapsed:.1f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
