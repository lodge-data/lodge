"""Bounded, checkpoint-safe concurrency for external connector files."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

ItemT = TypeVar("ItemT")


async def process_indexed_files(
    items: list[ItemT],
    *,
    start_index: int,
    concurrency: int,
    process_item: Callable[[int, ItemT], Coroutine[Any, Any, None]],
    on_item_complete: Callable[[int], None],
) -> None:
    """Process items concurrently without checkpointing across unfinished work.

    Items may finish out of order. ``on_item_complete`` receives only the
    highest contiguous next index, so a killed worker can safely resume without
    skipping an earlier in-flight item.
    """

    pending: asyncio.Queue[tuple[int, ItemT]] = asyncio.Queue()
    for index in range(start_index, len(items)):
        pending.put_nowait((index, items[index]))
    if pending.empty():
        return

    completed: set[int] = set()
    next_index = start_index
    completion_lock = asyncio.Lock()

    async def worker() -> None:
        nonlocal next_index
        while True:
            try:
                index, item = pending.get_nowait()
            except asyncio.QueueEmpty:
                return
            await process_item(index, item)
            async with completion_lock:
                completed.add(index)
                prior_next_index = next_index
                while next_index in completed:
                    completed.remove(next_index)
                    next_index += 1
                if next_index != prior_next_index:
                    on_item_complete(next_index)

    tasks = [
        asyncio.create_task(worker())
        for _ in range(min(max(1, concurrency), pending.qsize()))
    ]
    try:
        await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
