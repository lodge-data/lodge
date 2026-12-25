"""Cross-process native scratch reservation contracts."""

from __future__ import annotations

import json
import multiprocessing
import os
import signal
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    ScratchReservationCapacityError,
    reserve_scratch,
)


def test_reservations_share_one_atomic_free_space_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import scratch_reservations

    monkeypatch.setattr(
        scratch_reservations.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=10_000_000, used=0, free=10_000_000),
    )
    first_path, second_path = tmp_path / "first", tmp_path / "second"
    first_path.mkdir()
    second_path.mkdir()
    first = reserve_scratch(
        tmp_path,
        scratch=first_path,
        desired_bytes=8_000_000,
        minimum_bytes=1_000_000,
        free_reserve_bytes=0,
    )
    try:
        second = reserve_scratch(
            tmp_path,
            scratch=second_path,
            desired_bytes=8_000_000,
            minimum_bytes=1_000_000,
            free_reserve_bytes=0,
        )
        try:
            assert first.limit_bytes == 8_000_000
            assert 1_900_000 <= second.limit_bytes <= 2_000_000
            third_path = tmp_path / "third"
            third_path.mkdir()
            with pytest.raises(ScratchReservationCapacityError):
                reserve_scratch(
                    tmp_path,
                    scratch=third_path,
                    desired_bytes=8_000_000,
                    minimum_bytes=1_000_000,
                    free_reserve_bytes=0,
                )
        finally:
            second.release()
    finally:
        first.release()


def _hold_reservation(parent: str, ready: object, release: object) -> None:
    scratch = Path(parent) / f"child-{os.getpid()}"
    scratch.mkdir()
    reservation = reserve_scratch(
        Path(parent),
        scratch=scratch,
        desired_bytes=1024 * 1024,
        minimum_bytes=1024,
        free_reserve_bytes=0,
    )
    ready.put(reservation.token)
    release.wait(15)
    reservation.release()


def test_scratch_reservations_are_atomic_across_processes(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    ready = context.Queue()
    release = context.Event()
    processes = [
        context.Process(target=_hold_reservation, args=(str(tmp_path), ready, release))
        for _ in range(4)
    ]
    for process in processes:
        process.start()
    tokens = {ready.get(timeout=15) for _ in processes}
    registry = json.loads(
        (tmp_path / ".lodge-native-scratch-reservations.json").read_text()
    )
    assert len(tokens) == 4
    assert set(registry) == tokens
    release.set()
    for process in processes:
        process.join(timeout=15)
        assert process.exitcode == 0


def test_sigkill_reservation_is_reclaimed_by_next_store(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    ready = context.Queue()
    release = context.Event()
    process = context.Process(
        target=_hold_reservation,
        args=(str(tmp_path), ready, release),
    )
    process.start()
    dead_token = ready.get(timeout=15)
    os.kill(process.pid, signal.SIGKILL)
    process.join(timeout=15)
    assert process.exitcode == -signal.SIGKILL

    scratch = tmp_path / "replacement"
    scratch.mkdir()
    reservation = reserve_scratch(
        tmp_path,
        scratch=scratch,
        desired_bytes=1024 * 1024,
        minimum_bytes=1024,
        free_reserve_bytes=0,
    )
    try:
        registry = json.loads(
            (tmp_path / ".lodge-native-scratch-reservations.json").read_text()
        )
        assert dead_token not in registry
        assert reservation.token in registry
    finally:
        reservation.release()
