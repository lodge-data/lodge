"""Sealed counts alone cannot certify values or a final transaction."""

import sqlite3
from contextlib import closing
from uuid import UUID

import pytest

from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache_fence import (
    TimelineCacheFence,
)


def seed(db, source, normalized=1, legacy=1):
    db.execute(
        "INSERT INTO cache_groups VALUES (?,?,?,?,?,?)",
        (UUID(int=source).bytes, UUID(int=100).bytes, 0, "10", normalized, legacy),
    )


def test_complete_coverage_is_not_completion_or_a_held_final_transaction():
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        seed(db, 1)
        proof.seal([UUID(int=1)])
        assert proof.counts(UUID(int=1)) == {"normalized": 1, "legacy": 1}
        assert not proof.verified
        with pytest.raises(ValueError, match="has not completed"):
            proof.require_final_transaction(None)


@pytest.mark.parametrize("normalized,legacy", [(None, 1), (1, None), (None, None)])
def test_seal_requires_both_layouts(normalized, legacy):
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        seed(db, 1, normalized, legacy)
        with pytest.raises(ValueError, match="incomplete"):
            proof.seal([UUID(int=1)])
        with pytest.raises(ValueError, match="Discard"):
            proof.seal([UUID(int=1)])


@pytest.mark.parametrize("expected", [[], [1, 1], [2], [1, 2]])
def test_seal_requires_exact_unique_source_coverage(expected):
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        seed(db, 1)
        with pytest.raises(ValueError, match="incomplete"):
            proof.seal([UUID(int=value) for value in expected])


@pytest.mark.parametrize("count", [-1, 1025, True, None, 1.5])
def test_invalid_count_cannot_be_recorded(count):
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        with pytest.raises(ValueError, match="Invalid"):
            proof.record_count("normalized", UUID(int=1), count)
        assert proof.failed


def test_generation_metadata_stays_small_for_the_full_source_bound():
    with closing(sqlite3.connect(":memory:")) as db:
        proof = TimelineCacheFence(db, lambda: None)
        for source in range(1, 4001):
            seed(db, source, 678, 678)
        proof.seal([UUID(int=source) for source in range(1, 4001)])
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        assert pages * page_size < 1024**2
        assert not proof.verified
