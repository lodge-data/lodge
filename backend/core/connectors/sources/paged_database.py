"""Adapt a database driver's synchronous page iterator to the keyed table runtime."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from backend.core.connectors.providers.rest_tables import KeyedTableStream, preview
from backend.core.connectors.sources.base import Source


class PagedDatabaseSource(Source):
    OUTPUT_KINDS = ("tables",)
    RESTARTS_FROM_BEGINNING = True

    async def _pages(self, name, limit=None):
        batches = self._batches(limit)
        loop = asyncio.get_running_loop()
        # DB-API cursors may require thread affinity. Closing on the same worker
        # also orders cleanup after an in-flight fetch when the task is cancelled.
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            while True:
                self.sync.check_cancelled()
                page = await loop.run_in_executor(executor, next, batches, None)
                if page is None:
                    return
                yield page
        finally:
            try:
                await loop.run_in_executor(executor, batches.close)
            finally:
                executor.shutdown(wait=False)

    def streams(self):
        return [KeyedTableStream(self.sync, self.stream_name, self.stream_name, self._pages)]

    async def preview_sync(self, *, session_factory, connector, streams):
        return await preview(
            self.connector_type,
            streams,
            lambda name: self._pages(name, 5),
            key_column=self.sync.key_column,
        )

    def bind_runtime(self, *, session_factory, connector):
        self.sync.session_factory, self.sync.connector = session_factory, connector

    def set_cancel_checker(self, checker):
        self.sync.cancel = checker

    def materialized_source_path(self, stream):
        return self.sync.source_path(stream.name)

    def finalize_sync(self, *, session_factory, connector, processed_document_ids):
        return self.sync.result()
