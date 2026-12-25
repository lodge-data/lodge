"""A stand-in for the slice of paho's MQTT client the intake connection uses."""

from __future__ import annotations

from types import SimpleNamespace


class FakeClient:
    """The slice of paho's client the connection uses."""

    def __init__(self, peer: str = "93.184.216.34") -> None:
        self.acks: list[tuple[int, int]] = []
        self.subscribed: list[tuple[str, int]] = []
        self.disconnected = False
        self.looping = False
        self._peer = peer
        self.on_connect = self.on_disconnect = self.on_message = None

    def manual_ack_set(self, value: bool) -> None:
        assert value is True

    def reconnect_delay_set(self, min_delay: int, max_delay: int) -> None:
        self.delays = (min_delay, max_delay)

    def username_pw_set(self, username, password) -> None:
        self.credentials = (username, password)

    def tls_set(self) -> None:
        self.tls = True

    def connect_async(self, host, port, keepalive) -> None:
        self.target = (host, port, keepalive)

    def loop_start(self) -> None:
        self.looping = True

    def loop_stop(self) -> None:
        self.looping = False

    def subscribe(self, topics):
        self.subscribed = list(topics)
        return 0, 1

    def disconnect(self) -> None:
        self.disconnected = True

    def ack(self, mid: int, qos: int) -> int:
        self.acks.append((mid, qos))
        return 0

    def socket(self):
        return SimpleNamespace(getpeername=lambda: (self._peer, 1883))

    def deliver(self, topic: str, payload: bytes, mid: int, qos: int = 1) -> None:
        message = SimpleNamespace(topic=topic, payload=payload, mid=mid, qos=qos)
        self.on_message(self, None, message)
