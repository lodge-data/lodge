import threading
from pathlib import Path

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization import target_scratch
from backend.modules.ontology.tabular_mapping.materialization.target_scratch import (
    JoinTargetScratch,
)


def _configure_test_root(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr(target_scratch, "SCRATCH_ROOT", root)
    monkeypatch.setattr(target_scratch, "MIN_FREE_BYTES", 0)


def test_startup_removes_orphans_but_preserves_concurrent_stores(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_test_root(monkeypatch, tmp_path)
    orphan = tmp_path / f"{target_scratch.SCRATCH_PREFIX}orphan"
    orphan.mkdir()
    (orphan / ".owner.lock").touch()
    (orphan / "join.duckdb").write_bytes(b"orphan")

    first = JoinTargetScratch()
    try:
        assert not orphan.exists()
        second = JoinTargetScratch()
        try:
            assert first.path.exists()
            assert second.path.exists()
        finally:
            second.cleanup()
    finally:
        first.cleanup()


def test_simultaneous_start_never_reaps_a_live_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_test_root(monkeypatch, tmp_path)
    barrier = threading.Barrier(3)
    stores: list[JoinTargetScratch] = []
    failures: list[BaseException] = []

    def start() -> None:
        try:
            barrier.wait()
            stores.append(JoinTargetScratch())
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()
    try:
        assert failures == []
        assert len(stores) == 2
        assert all(store.path.exists() for store in stores)
    finally:
        for store in stores:
            store.cleanup()


def test_global_reservations_bound_concurrent_stores(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_test_root(monkeypatch, tmp_path)
    monkeypatch.setattr(target_scratch, "STORE_RESERVATION_BYTES", 100)
    monkeypatch.setattr(target_scratch, "GLOBAL_MAX_SCRATCH_BYTES", 200)
    first = JoinTargetScratch()
    second = JoinTargetScratch()
    try:
        with pytest.raises(MappingValidationError, match="reserved by concurrent runs"):
            JoinTargetScratch()
        first.cleanup()
        replacement = JoinTargetScratch()
        replacement.cleanup()
    finally:
        first.cleanup()
        second.cleanup()


def test_capacity_refusal_cleans_its_partial_scratch_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_test_root(monkeypatch, tmp_path)
    monkeypatch.setattr(target_scratch, "MIN_FREE_BYTES", 2**63)

    with pytest.raises(MappingValidationError, match="before exhausting worker disk"):
        JoinTargetScratch()

    assert list(tmp_path.glob(f"{target_scratch.SCRATCH_PREFIX}*")) == []


def test_guarded_statement_interrupts_when_cancellation_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_test_root(monkeypatch, tmp_path)
    monkeypatch.setattr(target_scratch, "_CANCEL_POLL_SECONDS", 0.0)
    interrupted = threading.Event()

    class Connection:
        def interrupt(self) -> None:
            interrupted.set()

        def execute(self, _sql):
            assert interrupted.wait(1)
            raise RuntimeError("interrupted")

    scratch = JoinTargetScratch()
    try:
        with pytest.raises(ValueError, match="cancelled"):
            scratch.execute_guarded(
                Connection(),
                "SELECT 1",
                cancellation_probe=lambda: (_ for _ in ()).throw(ValueError("cancelled")),
            )
    finally:
        scratch.cleanup()
