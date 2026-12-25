from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from backend.core.sandbox import package_proxy
from backend.core.sandbox.package_inventory import inventory


def test_registry_rejects_other_hosts_before_resolution(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("unapproved host must not be resolved")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    with pytest.raises(ValueError, match="not allowed"):
        package_proxy._connect_registry("169.254.169.254")


def test_registry_rejects_mixed_public_and_private_dns(monkeypatch):
    addresses = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: addresses)
    with pytest.raises(ValueError, match="public addresses"):
        package_proxy._connect_registry("pypi.org")


def test_broker_rejects_an_unapproved_host():
    # Use a short path because AF_UNIX has a strict platform path-length limit.
    import tempfile

    with tempfile.TemporaryDirectory(prefix="pkg-proxy-", dir="/tmp") as tmp:
        path = Path(tmp) / "broker.sock"
        with package_proxy.RegistryBroker(path):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.connect(str(path))
                client.sendall(json.dumps({"host": "127.0.0.1"}).encode() + b"\n")
                assert package_proxy._line(client) == b"error\n"


def test_broker_socket_is_group_accessible_but_not_world_accessible():
    """The build sandbox reaches the broker only through the jobs group."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="pkg-proxy-", dir="/tmp") as tmp:
        path = Path(tmp) / "broker.sock"
        with package_proxy.RegistryBroker(path):
            mode = path.stat().st_mode & 0o777
    assert mode == 0o660


def test_environment_inventory_detects_changes_and_rejects_symlinks(tmp_path: Path):
    root = tmp_path / "packages"
    root.mkdir()
    file = root / "example.py"
    file.write_text("before", encoding="utf-8")
    first = inventory(root)
    file.write_text("after", encoding="utf-8")
    assert inventory(root) != first
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic links"):
        inventory(root)
