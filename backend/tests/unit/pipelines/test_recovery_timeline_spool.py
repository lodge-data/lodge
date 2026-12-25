"""Comparison evidence preserves duplicate observations and source tie order."""

import sqlite3

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
    timeline_digest_spool,
)


def spool(path, **kwargs):
    return timeline_digest_spool(
        path,
        max_rows=10000,
        max_bytes=1024 * 1024,
        check_cancel=kwargs.get("check_cancel", lambda: None),
    )


def test_exact_order_duplicates_nulls_and_multiple_representations(tmp_path):
    path = tmp_path / "proof.sqlite"
    a, b, c = [bytes([n]) * 32 for n in (1, 2, 3)]
    with spool(path) as proof:
        proof.append(
            [
                ("team", 2, 0, a),
                ("team", 1, 1, b),
                ("team", 1, 2, c),
                ("team", None, 3, a),
                ("other", 0, 4, c),
            ]
        )
        proof.seal()
        expected = [(1, b), (1, c), (2, a), (None, a)]
        assert proof.compare("team", iter(expected)) == 4
        assert proof.compare("team", iter(expected)) == 4
        with pytest.raises(ValueError, match="every source identity"):
            proof.require_coverage()
        assert proof.compare("other", iter([(0, c)])) == 1
        assert proof.require_coverage() == {"identities": 2, "observations": 5}
    assert not path.exists()


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "extra",
        "value",
        "tie_order",
        "timestamp",
        "unknown",
        "timestamp_type",
        "digest_type",
    ],
)
def test_mismatch_poisoning_prevents_later_certification(tmp_path, damage):
    a, b = bytes(32), bytes([1]) * 32
    with spool(tmp_path / "proof") as proof:
        proof.append([("team", 1, 0, a), ("team", 1, 1, b)])
        proof.seal()
        assert proof.compare("team", iter([(1, a), (1, b)])) == 2
        rows = [(1, a), (1, b)]
        if damage == "missing":
            rows.pop()
        elif damage == "extra":
            rows.append((1, b))
        elif damage == "value":
            rows[1] = (1, a)
        elif damage == "tie_order":
            rows.reverse()
        elif damage == "timestamp":
            rows[0] = (0, a)
        elif damage == "timestamp_type":
            rows[0] = (True, a)
        elif damage == "digest_type":
            rows[0] = (1, bytearray(a))
        with pytest.raises(ValueError):
            proof.compare("unknown" if damage == "unknown" else "team", iter(rows))
        with pytest.raises(ValueError, match="failed timeline proof"):
            proof.require_coverage()


def test_storage_bound_and_existing_file_preservation(tmp_path):
    path = tmp_path / "proof"
    with timeline_digest_spool(
        path, max_rows=10000, max_bytes=32768, check_cancel=lambda: None
    ) as proof:
        with pytest.raises(sqlite3.DatabaseError):
            proof.append([(str(i) + "x" * 500, 0, i, bytes(32)) for i in range(1000)])
        assert path.stat().st_size <= 32768
        with pytest.raises(ValueError, match="failed timeline proof"):
            proof.seal()
    path.write_text("preserve")
    with pytest.raises(FileExistsError):
        with spool(path):
            pass
    assert path.read_text() == "preserve"


def test_out_of_order_source_and_cancel_close_scratch(tmp_path):
    path = tmp_path / "proof"
    with spool(path) as proof:
        proof.append([("team", 0, 1, bytes(32))])
        with pytest.raises(ValueError, match="Invalid ordered"):
            proof.append([("team", 0, 0, bytes(32))])
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        if calls == 4:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        with spool(path, check_cancel=cancel) as proof:
            proof.append([("team", 0, 0, bytes(32))])
            proof.seal()
    assert not path.exists()


@pytest.mark.parametrize(
    "damage", ["oversize", "unknown", "premature_shadow", "late_representative"]
)
def test_entity_evidence_bounds_and_phase_fail_closed(tmp_path, damage):
    with spool(tmp_path / "proof") as proof:
        proof.append([("team", 1, 0, bytes(32))])
        if damage == "late_representative":
            proof.seal()
        kwargs = (
            {"shadows": {"score": 1}}
            if damage == "premature_shadow"
            else {
                "representative": {"name": "x" * (256 * 1024) if damage == "oversize" else "team"}
            }
        )
        with pytest.raises(ValueError):
            proof.record_entity_evidence("unknown" if damage == "unknown" else "team", **kwargs)
        assert proof.failed


def test_released_values_cannot_be_reverified_but_keep_source_coverage(tmp_path):
    identity = "source"
    with timeline_digest_spool(
        tmp_path / "proof", max_rows=2, max_bytes=65536, check_cancel=lambda: None
    ) as proof:
        proof.append([(identity, 10, 0, b"a" * 32)])
        proof.seal()
        proof.compare(identity, [(10, b"a" * 32)])
        proof.release_verified_evidence(identity)
        assert proof.require_coverage() == {"identities": 1, "observations": 1}
        assert proof.db.execute("SELECT count(*) FROM observations").fetchone()[0] == 0
        with pytest.raises(ValueError, match="no matching source"):
            proof.compare(identity, [])


def test_unverified_source_values_cannot_be_released(tmp_path):
    with timeline_digest_spool(
        tmp_path / "proof", max_rows=2, max_bytes=65536, check_cancel=lambda: None
    ) as proof:
        proof.append([("source", 10, 0, b"a" * 32)])
        proof.seal()
        with pytest.raises(ValueError, match="unverified"):
            proof.release_verified_evidence("source")
        with pytest.raises(ValueError, match="Discard"):
            proof.require_coverage()
