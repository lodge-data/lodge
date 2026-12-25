from __future__ import annotations

import shutil
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from threading import Event

import paho.mqtt.client as mqtt
import pytest

from backend.modules.ontology.hive.mqtt_transport import create_bridge_client

pytestmark = pytest.mark.integration


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _sqlite_plugin(broker: Path) -> Path | None:
    candidates = [
        broker.parent.parent / "lib" / "mosquitto_persist_sqlite.so",
        Path("/usr/lib/x86_64-linux-gnu/mosquitto_persist_sqlite.so"),
        Path("/usr/lib/mosquitto_persist_sqlite.so"),
    ]
    return next((candidate for candidate in candidates if candidate.exists()), None)


def _start_broker(binary: Path, config: Path, port: int) -> subprocess.Popen[bytes]:
    process = subprocess.Popen(  # noqa: S603 -- exact locally installed binary
        [str(binary), "-c", str(config)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail("Mosquitto exited before accepting connections")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return process
        except OSError:
            time.sleep(0.05)
    process.kill()
    pytest.fail("Mosquitto did not start within five seconds")


def test_persistent_subscription_survives_bridge_and_broker_downtime(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    executable = shutil.which("mosquitto")
    if executable is None:
        pytest.skip("Mosquitto is not installed")
    broker = Path(executable).resolve()
    plugin = _sqlite_plugin(broker)
    if plugin is None:
        pytest.skip("Mosquitto SQLite persistence plugin is not installed")

    port = _free_port()
    persistence_dir = tmp_path / "state"
    persistence_dir.mkdir()
    config = tmp_path / "mosquitto.conf"
    broker_log = tmp_path / "mosquitto.log"
    config.write_text(
        "\n".join(
            [
                f"listener {port} 127.0.0.1",
                "allow_anonymous true",
                f"persistence_location {persistence_dir}/",
                f"global_plugin {plugin}",
                "plugin_opt_sync full",
                "plugin_opt_flush_period 0",
                f"log_dest file {broker_log}",
                "log_type all",
            ]
        )
    )
    process = _start_broker(broker, config, port)

    def stop_broker() -> None:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)

    request.addfinalizer(stop_broker)

    subscribed = Event()
    received = Event()
    redelivered = Event()
    deliveries: list[tuple[int, int]] = []

    def on_message(_client, _userdata, message) -> None:
        if message.payload == b"durable":
            deliveries.append((message.mid, message.qos))
            received.set()
            if len(deliveries) == 2:
                redelivered.set()

    subscriber = create_bridge_client(
        mqtt,
        project_id="broker-restart-test",
        on_message=on_message,
    )

    def on_subscribe(_client, _userdata, _mid, _reason_codes, _properties) -> None:
        subscribed.set()

    subscriber.on_subscribe = on_subscribe
    subscriber.connect("127.0.0.1", port)
    subscriber.loop_start()
    assert subscribed.wait(5)
    subscriber.disconnect()
    subscriber.loop_stop()

    publisher = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    publisher.connect("127.0.0.1", port)
    publisher.loop_start()
    publication = publisher.publish("hive/obs/cam-a/tracklets", b"durable", qos=1)
    publication.wait_for_publish(timeout=5)
    assert publication.is_published()
    publisher.disconnect()
    publisher.loop_stop()

    # The publisher ACK can precede the plugin's queued-message commit.
    # Crash the broker only after the offline subscription has a durable row.
    queued_messages = 0
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with sqlite3.connect(persistence_dir / "mosquitto.sqlite3") as queue_db:
            queued_messages = queue_db.execute("SELECT count(*) FROM client_msgs").fetchone()[0]
        if queued_messages:
            break
        time.sleep(0.05)
    assert queued_messages, "the offline subscription was not persisted"

    process.kill()
    process.wait(timeout=5)
    process = _start_broker(broker, config, port)
    subscriber.connect("127.0.0.1", port)
    subscriber.loop_start()
    try:
        assert received.wait(5), broker_log.read_text()
        subscriber.disconnect()
        subscriber.loop_stop()
        subscriber.connect("127.0.0.1", port)
        subscriber.loop_start()
        assert redelivered.wait(5), "an uncommitted bridge delivery was not redelivered"
        mid, qos = deliveries[-1]
        subscriber.ack(mid, qos)
    finally:
        subscriber.disconnect()
        subscriber.loop_stop()
        process.terminate()
        process.wait(timeout=5)
