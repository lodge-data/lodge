"""A purge too large for one statement was impossible, not merely slow.

``statement_timeout`` is enforced per statement, and the purge runs inside one
transaction, so a cancelled DELETE rolled back everything the run had done.
Every retry then started from zero and cancelled at the same size -- the
mapping stayed wedged with its outputs live, and the queue behind it filled
with work that could never drain.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.ontology.purge.batching import PURGE_ID_BATCH, id_batches

pytestmark = pytest.mark.unit


class TestIdBatches:
    def test_a_small_set_is_one_statement(self) -> None:
        ids = [uuid.uuid4() for _ in range(10)]

        assert [len(batch) for batch in id_batches(ids)] == [10]

    def test_no_batch_exceeds_the_bound(self) -> None:
        """The bound is the whole point: it is what keeps any single statement
        inside the timeout."""
        ids = [uuid.uuid4() for _ in range(PURGE_ID_BATCH * 2 + 37)]

        batches = list(id_batches(ids))

        assert all(len(batch) <= PURGE_ID_BATCH for batch in batches)
        assert len(batches) == 3

    def test_every_id_is_purged_exactly_once(self) -> None:
        """Batching must not drop or duplicate: a missed id leaves an orphaned
        row that no later purge will look for."""
        ids = [uuid.uuid4() for _ in range(PURGE_ID_BATCH + 1)]

        flattened = [row_id for batch in id_batches(ids) for row_id in batch]

        assert sorted(flattened) == sorted(ids)
        assert len(flattened) == len(set(flattened))

    def test_an_empty_set_issues_no_statement(self) -> None:
        assert list(id_batches([])) == []

    def test_a_set_is_accepted_and_ordered_deterministically(self) -> None:
        """Callers hold ids in sets. Two runs over the same ids must touch
        rows in the same sequence, so a partial failure is reproducible."""
        ids = {uuid.uuid4() for _ in range(50)}

        first = [row_id for batch in id_batches(ids) for row_id in batch]
        second = [row_id for batch in id_batches(ids) for row_id in batch]

        assert first == second == sorted(ids)

    def test_batch_size_must_be_usable(self) -> None:
        with pytest.raises(ValueError, match="at least 1"):
            list(id_batches([uuid.uuid4()], size=0))


class TestPurgeCallSitesAreBatched:
    """The helper only helps where it is actually used.

    These read the source rather than driving a purge, because reproducing a
    statement timeout needs a dataset far larger than a unit test should build
    -- and an unbatched call site is a source-level fact.
    """

    def _source(self, name: str) -> str:
        from pathlib import Path

        import backend.core.ontology.purge as purge_package

        return (Path(purge_package.__file__).parent / name).read_text()

    @pytest.mark.parametrize(
        ("module", "helper"),
        [
            ("statements.py", "delete_ids"),
            ("statements.py", "archive_entities"),
            ("mapping_links.py", "_delete_compact_assertions"),
        ],
    )
    def test_the_bulk_helper_batches(self, module: str, helper: str) -> None:
        source = self._source(module)
        body = source.split(f"def {helper}(", 1)[1].split("\ndef ", 1)[0]

        assert "id_batches(" in body, f"{module}:{helper} issues one unbatched statement"

    def test_no_other_purge_module_archives_entities(self) -> None:
        """Archiving entities is a set-based UPDATE over the same id set, and
        is cancelled by the same timeout as the deletes. The one batched
        helper is where every purge does it."""
        from pathlib import Path

        import backend.core.ontology.purge as purge_package

        archiving = {
            path.name
            for path in Path(purge_package.__file__).parent.glob("*.py")
            if "update(Entity)" in path.read_text()
        }
        assert archiving == {"statements.py"}
