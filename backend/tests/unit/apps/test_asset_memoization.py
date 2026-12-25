"""Tests for the memoization signature + cache comparison."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.modules.asset_graph import compute_signature, should_rerun

pytestmark = pytest.mark.unit


def _utc(year: int, month: int, day: int, hour: int = 0) -> datetime:
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


class TestSignatureStability:
    def test_same_inputs_produce_same_signature(self) -> None:
        inputs = {"raw": _utc(2026, 4, 19)}
        a = compute_signature("cleaned", upstream_timestamps=inputs)
        b = compute_signature("cleaned", upstream_timestamps=inputs)
        assert a == b

    def test_dict_order_doesnt_affect_signature(self) -> None:
        # Keys sorted before hashing — Python dict insertion order
        # can't produce a different hash.
        sig_a = compute_signature(
            "consumer",
            upstream_timestamps={
                "a": _utc(2026, 1, 1),
                "b": _utc(2026, 1, 2),
            },
        )
        sig_b = compute_signature(
            "consumer",
            upstream_timestamps={
                "b": _utc(2026, 1, 2),
                "a": _utc(2026, 1, 1),
            },
        )
        assert sig_a == sig_b


class TestSignatureSensitivity:
    def test_different_keys_hash_differently(self) -> None:
        inputs = {"raw": _utc(2026, 4, 19)}
        assert compute_signature("a", upstream_timestamps=inputs) != compute_signature(
            "b", upstream_timestamps=inputs
        )

    def test_different_upstream_timestamps_hash_differently(self) -> None:
        a = compute_signature("c", upstream_timestamps={"raw": _utc(2026, 4, 19, 10)})
        b = compute_signature("c", upstream_timestamps={"raw": _utc(2026, 4, 19, 11)})
        assert a != b

    def test_partition_key_affects_signature(self) -> None:
        inputs = {"raw": _utc(2026, 4, 19)}
        a = compute_signature("c", upstream_timestamps=inputs, partition_key="2026-04-19")
        b = compute_signature("c", upstream_timestamps=inputs, partition_key="2026-04-20")
        assert a != b

    def test_code_version_affects_signature(self) -> None:
        inputs = {"raw": _utc(2026, 4, 19)}
        a = compute_signature("c", upstream_timestamps=inputs, code_version="v1")
        b = compute_signature("c", upstream_timestamps=inputs, code_version="v2")
        assert a != b


class TestNullTimestamps:
    def test_none_upstream_timestamp_is_distinct_from_absent(self) -> None:
        # {"raw": None} and {} must produce DIFFERENT signatures —
        # "upstream never materialized" is a different state from
        # "upstream was never declared as a dep."
        a = compute_signature("c", upstream_timestamps={"raw": None})
        b = compute_signature("c", upstream_timestamps={})
        assert a != b

    def test_none_upstream_timestamp_stable(self) -> None:
        a = compute_signature("c", upstream_timestamps={"raw": None})
        b = compute_signature("c", upstream_timestamps={"raw": None})
        assert a == b


class TestTimezoneNormalization:
    def test_naive_and_aware_same_instant_same_sig(self) -> None:
        # Naive DB reads + aware runtime now must produce the same
        # signature when they represent the same instant. Without
        # the _iso normalization, a naive ts would hash differently
        # than its UTC-aware form and every scheduler tick would
        # force a recompute even when nothing changed.
        aware = _utc(2026, 4, 19, 14)
        naive = aware.replace(tzinfo=None)
        a = compute_signature("c", upstream_timestamps={"raw": aware})
        b = compute_signature("c", upstream_timestamps={"raw": naive})
        assert a == b


class TestShouldRerun:
    def test_none_last_forces_rerun(self) -> None:
        assert should_rerun(current="abc", last=None) is True

    def test_equal_skips_rerun(self) -> None:
        assert should_rerun(current="abc", last="abc") is False

    def test_different_forces_rerun(self) -> None:
        assert should_rerun(current="abc", last="def") is True

    def test_length_mismatch_safe(self) -> None:
        # hmac.compare_digest handles length differences without
        # a separate guard — length-mismatch means "different,"
        # which should_rerun correctly translates to "yes rerun."
        assert should_rerun(current="short", last="a_much_longer_string") is True


class TestDelimiterInjectionGuards:
    def test_partition_key_with_newline_rejected(self) -> None:
        # A custom PartitionSpec that emits keys with \n could
        # forge a collision with a different (asset, upstream)
        # combo via the line-delimited serialization. Reject at
        # compute_signature to prevent silent cache hits.
        with pytest.raises(ValueError, match="partition_key"):
            compute_signature(
                "c",
                upstream_timestamps={},
                partition_key="good\nup:other=2026-01-01",
            )

    def test_partition_key_with_colon_rejected(self) -> None:
        with pytest.raises(ValueError, match="partition_key"):
            compute_signature(
                "c",
                upstream_timestamps={},
                partition_key="2026-04-19:fake",
            )

    def test_code_version_with_newline_rejected(self) -> None:
        with pytest.raises(ValueError, match="code_version"):
            compute_signature(
                "c",
                upstream_timestamps={},
                code_version="v1\nkey:other",
            )


class TestSignatureHexFormat:
    def test_signature_is_sha256_hex(self) -> None:
        sig = compute_signature("x", upstream_timestamps={})
        assert len(sig) == 64
        assert all(c in "0123456789abcdef" for c in sig)
