"""One reconnecting MQTT subscription, batched into the intake pipeline.

Delivery is at-least-once and the broker is the buffer. A message is acknowledged
to the broker only after its batch is in the raw ledger, so a crash, a database
outage or a restart makes the broker redeliver rather than lose data. The
connector's live pipeline reads the ledger from there. The session is persistent
(``clean_session=False``) and the
client id is stable so the broker queues messages while this worker is away.
Redelivery is harmless because the ledger and every write are idempotent.

Backpressure is the bounded queue between the network thread and the writer: when
the writer falls behind, the network thread blocks, the broker stops receiving
acknowledgements and holds its own backlog. Memory stays bounded.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from backend.modules.machine_intake import metrics
from backend.modules.machine_intake.broker_policy import peer_allowed
from backend.modules.machine_intake.decode import Delivery
from backend.modules.machine_intake.ingest import (
    IntakeProcessingError,
    SessionFactory,
    process_batch,
)
from backend.modules.machine_intake.limits import THROTTLED_PREFIX, admit
from backend.modules.machine_intake.sources import MqttSettings, SourceContext
from backend.modules.machine_intake.topics import subscription_filters

logger = logging.getLogger(__name__)
QOS = 1
MAX_PENDING = 5000
BACKOFF_START = 1.0
BACKOFF_MAX = 30.0
THROTTLE_PAUSE_MAX = 30.0
KEEPALIVE_SECONDS = 30


@dataclass(frozen=True)
class _Pending:
    delivery: Delivery
    mid: int
    qos: int


class SourceConnection:
    """The broker subscription for one source. Thread-safe state; no database writes
    from the network thread."""

    def __init__(
        self,
        ctx: SourceContext,
        mqtt_settings: MqttSettings,
        password: str | None,
        *,
        session_factory: SessionFactory,
        client_factory: Callable[[str], Any],
        flush_seconds: float,
        flush_messages: int,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.ctx = ctx
        self.settings = mqtt_settings
        self._password = password
        self._session_factory = session_factory
        self._client_factory = client_factory
        self._flush_seconds = flush_seconds
        self._flush_messages = flush_messages
        self._sleep = sleep
        self._queue: queue.Queue[_Pending] = queue.Queue(maxsize=MAX_PENDING)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._writer: threading.Thread | None = None
        self._client: Any = None
        self.state = "connecting"
        self.last_error: str | None = None
        self.connected_at: datetime | None = None
        self.ended = False

    # -- lifecycle -------------------------------------------------------

    def start(self) -> None:
        client_id = self.settings.client_id or f"lodge-mi-{self.ctx.id.hex[:20]}"
        client = self._client_factory(client_id)
        client.manual_ack_set(True)
        client.reconnect_delay_set(min_delay=1, max_delay=60)
        if self.settings.username:
            client.username_pw_set(self.settings.username, self._password)
        if self.settings.tls:
            client.tls_set()
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        client.connect_async(self.settings.host, self.settings.port, KEEPALIVE_SECONDS)
        client.loop_start()
        # Last, so a failure above leaves no thread behind. Messages that arrive before
        # it runs wait in the bounded queue.
        self._writer = threading.Thread(
            target=self._write_loop, name=f"machine-intake-{self.ctx.id}", daemon=True
        )
        self._writer.start()

    def stop(self, timeout: float = 30.0) -> None:
        """Stop reading, apply what is already queued, then disconnect."""

        self._stop.set()
        client = self._client
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()
        if self._writer is not None:
            self._writer.join(timeout)
        self.ended = True
        with self._lock:
            self.state = "disconnected"

    @property
    def depth(self) -> int:
        return self._queue.qsize()

    def snapshot(self) -> tuple[str, str | None, datetime | None]:
        with self._lock:
            return self.state, self.last_error, self.connected_at

    # -- paho callbacks (network thread) --------------------------------

    def _on_connect(
        self, client: Any, _userdata: Any, _flags: Any, reason_code: Any, _props: Any
    ) -> None:
        if getattr(reason_code, "is_failure", False):
            self._set("error", f"Broker refused the connection: {reason_code}")
            return
        peer = self._peer(client)
        if peer is not None and not peer_allowed(self.settings.host, peer):
            self._set("error", "Broker address is not permitted by the network policy")
            client.disconnect()
            self.ended = True
            return
        filters = subscription_filters(self.ctx.mapping, self.settings.topic_filters)
        result, _mid = client.subscribe([(topic_filter, QOS) for topic_filter in filters])
        if int(result) != 0:
            self._set("error", f"Subscription failed with code {result}")
            return
        with self._lock:
            self.state = "connected"
            self.last_error = None
            self.connected_at = datetime.now(timezone.utc)
        logger.info("machine intake source %s connected to %s", self.ctx.id, self.settings.host)

    def _on_disconnect(self, _client: Any, _userdata: Any, *args: Any) -> None:
        if not self._stop.is_set():
            self._set("disconnected", "Connection to the broker was lost; reconnecting")

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        pending = _Pending(
            Delivery(
                topic=str(message.topic),
                payload=bytes(message.payload),
                transport="mqtt",
                received_at=datetime.now(timezone.utc),
            ),
            mid=int(message.mid),
            qos=int(message.qos),
        )
        while not self._stop.is_set():
            try:
                self._queue.put(pending, timeout=0.5)
                return
            except queue.Full:
                continue

    @staticmethod
    def _peer(client: Any) -> str | None:
        try:
            return str(client.socket().getpeername()[0])
        except (AttributeError, OSError, IndexError, TypeError):
            return None

    def _set(self, state: str, error: str | None) -> None:
        with self._lock:
            self.state = state
            self.last_error = error
        if error:
            logger.warning("machine intake source %s: %s", self.ctx.id, error)

    # -- writer thread ---------------------------------------------------

    def _write_loop(self) -> None:
        while not (self._stop.is_set() and self._queue.empty()):
            batch = self._collect()
            if batch:
                self._apply(batch)

    def _collect(self) -> list[_Pending]:
        try:
            first = self._queue.get(timeout=0.5)
        except queue.Empty:
            return []
        batch = [first]
        deadline = time.monotonic() + self._flush_seconds
        while len(batch) < self._flush_messages:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(self._queue.get(timeout=min(remaining, 0.25)))
            except queue.Empty:
                if self._stop.is_set():
                    break
        return batch

    def _within_limits(self, deliveries: list[Delivery]) -> bool:
        """Hold the batch, unacknowledged, until the source is under its ceilings."""

        size = sum(len(d.payload) for d in deliveries)
        while not self._stop.is_set():
            verdict = admit(self.ctx.id, len(deliveries), size)
            if verdict.admitted:
                with self._lock:
                    if (self.last_error or "").startswith(THROTTLED_PREFIX):
                        self.last_error = None
                return True
            with self._lock:
                self.last_error = verdict.reason
            metrics.BATCH_FAILURES.labels(stage="throttled").inc()
            self._sleep(min(float(verdict.retry_after), THROTTLE_PAUSE_MAX))
        return False

    def _apply(self, batch: list[_Pending]) -> None:
        deliveries = [item.delivery for item in batch]
        if not self._within_limits(deliveries):
            return  # Stopping: the broker redelivers what was never acknowledged.
        backoff = BACKOFF_START
        while True:
            try:
                process_batch(self._session_factory, self.ctx, deliveries)
                break
            except Exception as exc:
                # Nothing was retained, so the broker's copy is the only one: never
                # acknowledge it. The failure stays visible in the endpoint's health.
                stage = "retain" if isinstance(exc, IntakeProcessingError) else "unexpected"
                metrics.BATCH_FAILURES.labels(stage=stage).inc()
                logger.exception("machine intake source %s could not retain a batch", self.ctx.id)
                if self._stop.is_set():
                    return  # Unacknowledged: the broker redelivers after restart.
            self._sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)
        self._acknowledge(batch)

    def _acknowledge(self, batch: list[_Pending]) -> None:
        client = self._client
        for item in batch:
            if item.qos:
                client.ack(item.mid, item.qos)


__all__ = ["SourceConnection"]
