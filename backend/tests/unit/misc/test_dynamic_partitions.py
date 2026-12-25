"""Tests for the DynamicPartitionsSpec primitive."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.modules.asset_graph import (
    DynamicPartitionsSpec,
    add_partition_key,
    has_partition_key,
    partition_keys,
    remove_partition_key,
)

pytestmark = pytest.mark.unit


class TestSpec:
    def test_empty_name_rejected(self) -> None:
        with pytest.raises(ValueError):
            DynamicPartitionsSpec(name="")

    def test_whitespace_only_name_rejected(self) -> None:
        with pytest.raises(ValueError):
            DynamicPartitionsSpec(name="   ")

    def test_name_length_cap(self) -> None:
        with pytest.raises(ValueError):
            DynamicPartitionsSpec(name="x" * 129)

    def test_specs_with_same_name_are_equal(self) -> None:
        # Frozen dataclass: same name → equal + hashable. Two
        # references to "documents" alias the same partition set.
        a = DynamicPartitionsSpec(name="documents")
        b = DynamicPartitionsSpec(name="documents")
        assert a == b
        assert hash(a) == hash(b)

    def test_name_whitespace_stripped(self) -> None:
        """Trailing/leading whitespace is normalized at construction
        so ``"documents "`` aliases the canonical ``"documents"``
        dimension instead of silently creating an isolated orphan.
        Common in practice: a config string carrying a stray
        trailing newline or space."""
        a = DynamicPartitionsSpec(name="  documents  ")
        b = DynamicPartitionsSpec(name="documents")
        assert a.name == "documents"
        assert a == b


class TestAdd:
    def test_add_then_list_returns_key(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        add_partition_key(db_session, spec, "doc-1")
        db_session.commit()
        assert partition_keys(db_session, spec) == ("doc-1",)

    def test_add_idempotent(self, db_session: Session) -> None:
        """Adding the same key twice is a no-op (no IntegrityError).
        Sensors that re-emit on every event for the same entity
        rely on this — without it, every duplicate add would have
        to be wrapped in try/except by every caller."""
        spec = DynamicPartitionsSpec(name="documents")
        add_partition_key(db_session, spec, "doc-1")
        add_partition_key(db_session, spec, "doc-1")
        db_session.commit()
        assert partition_keys(db_session, spec) == ("doc-1",)

    def test_empty_key_rejected(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        with pytest.raises(ValueError):
            add_partition_key(db_session, spec, "")

    def test_overlong_key_rejected(self, db_session: Session) -> None:
        # 257 chars > 256 column max — fail at the call boundary
        # rather than silently 23502/22001 at INSERT time.
        spec = DynamicPartitionsSpec(name="documents")
        with pytest.raises(ValueError):
            add_partition_key(db_session, spec, "x" * 257)

    def test_add_returns_keys_sorted(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        add_partition_key(db_session, spec, "doc-c")
        add_partition_key(db_session, spec, "doc-a")
        add_partition_key(db_session, spec, "doc-b")
        db_session.commit()
        # Ordering is sorted ascending — pinned for determinism so
        # tests + backfill UI list partitions consistently.
        assert partition_keys(db_session, spec) == ("doc-a", "doc-b", "doc-c")


class TestRemove:
    def test_remove_existing_returns_true(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        add_partition_key(db_session, spec, "doc-1")
        db_session.commit()
        assert remove_partition_key(db_session, spec, "doc-1") is True
        db_session.commit()
        assert partition_keys(db_session, spec) == ()

    def test_remove_missing_returns_false(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        # Branch on the boolean: callers can distinguish "actually
        # deleted" from "wasn't there".
        assert remove_partition_key(db_session, spec, "doc-1") is False

    def test_remove_empty_key_rejected(self, db_session: Session) -> None:
        """Mirrors the add guard. Caller passing an empty string
        (e.g., uninitialised variable) gets a clear ValueError
        rather than a silent False."""
        spec = DynamicPartitionsSpec(name="documents")
        with pytest.raises(ValueError):
            remove_partition_key(db_session, spec, "")


class TestPerSpecIsolation:
    def test_keys_are_scoped_to_their_spec_name(self, db_session: Session) -> None:
        """Two specs with different names share no partition keys.
        A sensor adding to ``documents`` must not show up under
        ``datatables`` — partition isolation is the whole point
        of having a name."""
        docs = DynamicPartitionsSpec(name="documents")
        tables = DynamicPartitionsSpec(name="datatables")
        add_partition_key(db_session, docs, "shared-id")
        add_partition_key(db_session, tables, "shared-id")
        db_session.commit()
        assert partition_keys(db_session, docs) == ("shared-id",)
        assert partition_keys(db_session, tables) == ("shared-id",)
        # Removing from one leaves the other intact.
        remove_partition_key(db_session, docs, "shared-id")
        db_session.commit()
        assert partition_keys(db_session, docs) == ()
        assert partition_keys(db_session, tables) == ("shared-id",)


class TestHas:
    def test_has_present(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        add_partition_key(db_session, spec, "doc-1")
        db_session.commit()
        assert has_partition_key(db_session, spec, "doc-1") is True

    def test_has_missing(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="documents")
        assert has_partition_key(db_session, spec, "ghost") is False

    def test_has_isolated_per_spec(self, db_session: Session) -> None:
        docs = DynamicPartitionsSpec(name="documents")
        tables = DynamicPartitionsSpec(name="datatables")
        add_partition_key(db_session, docs, "shared")
        db_session.commit()
        assert has_partition_key(db_session, docs, "shared") is True
        assert has_partition_key(db_session, tables, "shared") is False
