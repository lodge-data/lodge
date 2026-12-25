"""Cohort cache decoding preserves the standard JSON decoder's values."""

import json
import math
import random
import struct
import uuid
import zlib

import pytest

from backend.modules.ontology.timeseries import summary_cache_storage as storage


def test_compressed_cohort_preserves_numbers_strings_and_nested_values():
    generator = random.Random(2026)
    numbers = []
    while len(numbers) < 4096:
        number = struct.unpack("!d", generator.randbytes(8))[0]
        if math.isfinite(number):
            numbers.append(number)
    owner = uuid.uuid4()
    values = {
        "numbers": numbers,
        "large_integer": 2**4000,
        "negative_zero": -0.0,
        "unicode": "basketball \U0001f3c0 \u2028 \u0000",
        "nested": [{"x": [None, True, False, {"y": "value"}]}],
    }
    source = {str(owner): [{"values": values}]}
    payload = storage.encode_payload(source)
    decoded = storage.decode_cohort_payload(payload)
    expected = {owner: source[str(owner)]}
    assert json.dumps(decoded[owner], ensure_ascii=True) == json.dumps(
        expected[owner], ensure_ascii=True
    )


def test_lone_surrogate_uses_the_standard_decoder(monkeypatch):
    owner = uuid.uuid4()
    source = {str(owner): [{"values": {"name": "\ud800"}}]}
    payload = storage.encode_payload(source)
    original = storage.json.loads
    fallback_calls = []

    def fallback(value):
        fallback_calls.append(True)
        return original(value)

    monkeypatch.setattr(storage.json, "loads", fallback)
    assert storage.decode_cohort_payload(payload) == {owner: source[str(owner)]}
    assert fallback_calls == [True]


def test_deeply_nested_values_remain_readable():
    owner = uuid.uuid4()
    nested = "value"
    for _ in range(250):
        nested = [nested]
    source = {str(owner): [{"values": {"nested": nested}}]}
    assert storage.decode_cohort_payload(storage.encode_payload(source)) == {
        owner: source[str(owner)]
    }


@pytest.mark.parametrize("compressed", [False, True])
def test_invalid_cohort_is_not_accepted(compressed):
    raw = b'{"not-a-uuid":[{"values":{}}]}'
    payload = storage.COMPRESSED_PREFIX + zlib.compress(raw) if compressed else raw
    with pytest.raises(ValueError):
        storage.decode_cohort_payload(payload)
