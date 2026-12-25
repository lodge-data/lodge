from __future__ import annotations

import os
from pathlib import Path

import pytest

from edge.hive_message_auth import load_signing_key, sign_payload, verify_payload

KEY = b"a" * 32


def test_signed_payload_verifies_and_tampering_does_not() -> None:
    signed = sign_payload({"device_key": "mark-phone", "present": True}, KEY)

    assert verify_payload(signed, KEY)
    signed["present"] = False
    assert not verify_payload(signed, KEY)


@pytest.mark.parametrize(
    "payload",
    [
        {"signature": "not-a-signature"},
        {"value": float("nan"), "signature": "0" * 64},
        {"value": object(), "signature": "0" * 64},
    ],
)
def test_malformed_signed_payload_fails_closed(payload: dict) -> None:
    assert not verify_payload(payload, KEY)


def test_signing_rejects_a_payload_that_already_has_a_signature() -> None:
    with pytest.raises(ValueError, match="already contain"):
        sign_payload({"signature": "0" * 64}, KEY)


def _key_file(path: Path, key: bytes = KEY, mode: int = 0o600) -> Path:
    path.write_bytes(key)
    path.chmod(mode)
    return path


def test_private_signing_key_file_loads(tmp_path: Path) -> None:
    assert load_signing_key(_key_file(tmp_path / "hive.key")) == KEY


def test_short_signing_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 32 bytes"):
        load_signing_key(_key_file(tmp_path / "hive.key", b"too-short"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission contract")
def test_readable_signing_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="group or others"):
        load_signing_key(_key_file(tmp_path / "hive.key", mode=0o644))
