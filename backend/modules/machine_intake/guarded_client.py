"""An MQTT client whose every connection goes to an address validated just before dialing."""

from __future__ import annotations

import socket

import paho.mqtt.client as mqtt

from backend.modules.machine_intake.broker_policy import connect_validated


class GuardedClient(mqtt.Client):
    """paho resolves the broker name itself on every connect and reconnect. This replaces
    only the TCP dial: it validates and connects to a resolved IP, while paho keeps the
    configured hostname for the TLS handshake, so SNI and certificate hostname checks
    still run against the name the operator entered."""

    def _create_socket_connection(self) -> socket.socket:
        if self._get_proxy():
            raise OSError("proxied MQTT connections are not supported by machine intake")
        return connect_validated(
            self._host,
            self._port,
            self._connect_timeout,
            (self._bind_address, self._bind_port),
        )


__all__ = ["GuardedClient"]
