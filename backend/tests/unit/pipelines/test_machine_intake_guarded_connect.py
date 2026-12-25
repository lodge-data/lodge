"""A broker name is resolved and checked immediately before every dial."""

from __future__ import annotations

import socket
import ssl
from types import SimpleNamespace

import paho.mqtt.client as mqtt
import pytest

from backend.config import settings
from backend.modules.machine_intake import guarded_client
from backend.modules.machine_intake.broker_policy import BrokerAddressRefused, connect_validated
from backend.modules.machine_intake.guarded_client import GuardedClient

pytestmark = pytest.mark.unit


def _answers(*addresses: str):
    return lambda host, port, proto=0: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses
    ]


class Dials:
    def __init__(self) -> None:
        self.targets: list[tuple] = []

    def __call__(self, address, timeout, source):
        self.targets.append(address)
        return SimpleNamespace(peer=address)


def test_a_name_that_now_resolves_to_an_internal_address_is_never_dialed() -> None:
    dials = Dials()

    with pytest.raises(BrokerAddressRefused, match="internal address"):
        connect_validated(
            "broker.example.com", 8883, 5, resolver=_answers("10.0.0.7"), connector=dials
        )

    assert dials.targets == []


@pytest.mark.parametrize("internal", ["127.0.0.1", "169.254.169.254", "192.168.1.5", "::1"])
def test_loopback_metadata_and_lan_addresses_are_refused(internal: str) -> None:
    dials = Dials()

    with pytest.raises(BrokerAddressRefused):
        connect_validated("b.example.com", 1883, 5, resolver=_answers(internal), connector=dials)

    assert dials.targets == []


def test_one_internal_answer_among_public_ones_refuses_the_whole_name() -> None:
    dials = Dials()

    with pytest.raises(BrokerAddressRefused):
        connect_validated(
            "b.example.com",
            1883,
            5,
            resolver=_answers("93.184.216.34", "10.0.0.7"),
            connector=dials,
        )

    assert dials.targets == []


def test_a_public_name_is_dialed_by_its_checked_address_not_by_name() -> None:
    dials = Dials()

    connect_validated("b.example.com", 1883, 5, resolver=_answers("93.184.216.34"), connector=dials)

    assert dials.targets == [("93.184.216.34", 1883)]


def test_the_operators_allowlist_lets_a_private_plant_broker_through(monkeypatch) -> None:
    monkeypatch.setattr(settings, "machine_intake_private_broker_hosts", "mqtt.plant.lan")
    dials = Dials()

    connect_validated("mqtt.plant.lan", 1883, 5, resolver=_answers("10.1.2.3"), connector=dials)

    assert dials.targets == [("10.1.2.3", 1883)]


def test_an_unresolvable_name_is_a_failed_attempt_the_client_will_retry() -> None:
    def gone(host, port, proto=0):
        raise socket.gaierror("no such host")

    with pytest.raises(BrokerAddressRefused, match="did not resolve"):
        connect_validated("nope.example.com", 1883, 5, resolver=gone, connector=Dials())


def test_the_client_resolves_again_on_every_connect_so_a_rebind_is_caught(monkeypatch) -> None:
    answers = iter([["93.184.216.34"], ["10.0.0.7"]])
    dials = Dials()
    monkeypatch.setattr(
        guarded_client,
        "connect_validated",
        lambda host, port, timeout, source: connect_validated(
            host, port, timeout, source, resolver=_answers(*next(answers)), connector=dials
        ),
    )
    client = GuardedClient(mqtt.CallbackAPIVersion.VERSION2, client_id="t")
    client._host, client._port = "rebind.example.com", 1883

    client._create_socket_connection()  # save-time style answer: public
    with pytest.raises(BrokerAddressRefused):
        client._create_socket_connection()  # reconnect: the name now points inside

    assert dials.targets == [("93.184.216.34", 1883)]


def test_tls_still_verifies_the_configured_hostname_while_dialing_the_checked_ip(
    monkeypatch,
) -> None:
    wrapped: dict = {}

    class Context:
        check_hostname = True

        def wrap_socket(self, sock, server_hostname=None, **kwargs):
            wrapped.update(sock=sock, server_hostname=server_hostname)
            return SimpleNamespace(do_handshake=lambda: None, settimeout=lambda value: None)

    dials = Dials()
    monkeypatch.setattr(
        guarded_client,
        "connect_validated",
        lambda host, port, timeout, source: connect_validated(
            host, port, timeout, source, resolver=_answers("93.184.216.34"), connector=dials
        ),
    )
    client = GuardedClient(mqtt.CallbackAPIVersion.VERSION2, client_id="t")
    client.tls_set_context(Context())  # type: ignore[arg-type]
    client._host, client._port = "plc-broker.example.com", 8883

    client._create_socket()

    assert dials.targets == [("93.184.216.34", 8883)]
    assert wrapped["server_hostname"] == "plc-broker.example.com"


def test_default_tls_context_requires_a_certificate_matching_the_name() -> None:
    client = GuardedClient(mqtt.CallbackAPIVersion.VERSION2, client_id="t")

    client.tls_set()

    context = client._ssl_context
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
