"""Token-bound public graph handle contract tests."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.modules.asset_graph.artifacts.public_binary import (
    PublicGraphUnavailableError,
    PublicNodeCodec,
)


def _token() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), token_hash="a" * 64)


def test_public_node_handles_round_trip_and_are_token_bound() -> None:
    entity_id = uuid.uuid4()
    token = _token()
    handle = PublicNodeCodec(token).encode(entity_id)

    assert PublicNodeCodec(token).decode(handle) == entity_id
    with pytest.raises(PublicGraphUnavailableError):
        PublicNodeCodec(_token()).decode(handle)


def test_public_node_codec_rejects_malformed_handles() -> None:
    with pytest.raises(PublicGraphUnavailableError):
        PublicNodeCodec(_token()).decode("not-hex")
    with pytest.raises(PublicGraphUnavailableError):
        PublicNodeCodec(_token()).decode("00")
