from __future__ import annotations

import asyncio

import pytest

from backend.core.connectors.runtime.concurrent_files import process_indexed_files

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_processes_files_with_bounded_concurrency() -> None:
    active = 0
    maximum_active = 0
    release = asyncio.Event()
    all_started = asyncio.Event()

    async def process(_index: int, _item: str) -> None:
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        if maximum_active == 3:
            all_started.set()
        await release.wait()
        active -= 1

    task = asyncio.create_task(
        process_indexed_files(
            ["a", "b", "c", "d"],
            start_index=0,
            concurrency=3,
            process_item=process,
            on_item_complete=lambda _next_index: None,
        )
    )
    await asyncio.wait_for(all_started.wait(), timeout=1)
    assert maximum_active == 3
    release.set()
    await task


@pytest.mark.asyncio
async def test_checkpoint_only_advances_over_contiguous_completions() -> None:
    releases = [asyncio.Event() for _ in range(3)]
    checkpoints: list[int] = []

    async def process(index: int, _item: str) -> None:
        await releases[index].wait()

    task = asyncio.create_task(
        process_indexed_files(
            ["a", "b", "c"],
            start_index=0,
            concurrency=3,
            process_item=process,
            on_item_complete=checkpoints.append,
        )
    )
    await asyncio.sleep(0)
    releases[2].set()
    await asyncio.sleep(0)
    releases[1].set()
    await asyncio.sleep(0)
    assert checkpoints == []
    releases[0].set()
    await task
    assert checkpoints == [3]


@pytest.mark.asyncio
async def test_resume_starts_at_checkpoint_index() -> None:
    processed: list[int] = []

    async def process(index: int, _item: str) -> None:
        processed.append(index)

    await process_indexed_files(
        ["a", "b", "c", "d"],
        start_index=2,
        concurrency=2,
        process_item=process,
        on_item_complete=lambda _next_index: None,
    )
    assert sorted(processed) == [2, 3]
