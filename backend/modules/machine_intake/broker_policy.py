"""Which broker addresses the intake worker may connect out to.

A source names a broker host, and the worker opens a connection to it from inside
Lodge's network. Left unchecked that is a way for a tenant to probe internal
services, so the host must resolve only to public addresses. A plant broker on a
private network is reachable only when the operator lists its exact hostname or
address in ``LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS``; tenants cannot widen it.
The peer address is checked again after the socket connects, which is what stops
a name that answers public to this check and private to the connection.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any, Callable

from lodge_egress import is_blocked_address, resolve_is_public

from backend.config import settings

_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)


class BrokerNotAllowed(ValueError):
    """The broker host cannot be used, with a reason the operator can act on."""


def allowed_private_hosts() -> frozenset[str]:
    raw = settings.machine_intake_private_broker_hosts
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


def normalize_host(host: str) -> str:
    value = host.strip().lower().strip("[]")
    if not value or "/" in value or "@" in value or " " in value:
        raise BrokerNotAllowed("broker host must be a bare hostname or IP address")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        if not _HOSTNAME.fullmatch(value):
            raise BrokerNotAllowed(f"{host!r} is not a valid broker hostname") from None
    return value


def assert_broker_host_allowed(host: str) -> str:
    """The normalized host, or ``BrokerNotAllowed`` naming why it is refused."""

    value = normalize_host(host)
    if value in allowed_private_hosts():
        return value
    if not resolve_is_public(value):
        raise BrokerNotAllowed(
            f"broker host {value!r} does not resolve to a public address. A broker on a "
            "private network must be listed by the operator in "
            "LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS."
        )
    return value


class BrokerAddressRefused(OSError):
    """Raised at connect time so the MQTT client treats it as a failed attempt and retries."""


def connect_validated(
    host: str,
    port: int,
    timeout: float,
    source_address: tuple[Any, int] | None = None,
    *,
    resolver: Callable[..., list] = socket.getaddrinfo,
    connector: Callable[..., socket.socket] = socket.create_connection,
) -> socket.socket:
    """Resolve ``host`` now, refuse any internal address, and dial the checked address.

    Called for every connect and reconnect, so a name that answered public when the
    source was saved cannot steer a later connection (or the credentials sent over it)
    to an internal service. The socket is opened to the validated IP, never to the
    name, so there is no second resolution to rebind.
    """

    trusted = normalize_host(host) in allowed_private_hosts()
    try:
        infos = resolver(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise BrokerAddressRefused(f"broker host {host!r} did not resolve: {exc}") from exc
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise BrokerAddressRefused(f"broker host {host!r} did not resolve")
    blocked = [address for address in addresses if is_blocked_address(address)]
    if blocked and not trusted:
        raise BrokerAddressRefused(
            f"broker host {host!r} resolves to an internal address ({blocked[0]}); "
            "refusing to connect"
        )
    last_error: OSError | None = None
    for address in addresses:
        try:
            return connector((address, port), timeout, source_address)
        except OSError as exc:
            last_error = exc
    raise last_error or BrokerAddressRefused(f"could not connect to {host!r}")


def peer_allowed(host: str, peer_address: str) -> bool:
    """Whether the connected peer address is acceptable for the configured host."""

    return host.strip().lower().strip("[]") in allowed_private_hosts() or not is_blocked_address(
        peer_address
    )


__all__ = [
    "BrokerAddressRefused",
    "BrokerNotAllowed",
    "connect_validated",
    "allowed_private_hosts",
    "assert_broker_host_allowed",
    "normalize_host",
    "peer_allowed",
]
