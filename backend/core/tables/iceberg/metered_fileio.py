"""Native Iceberg IO with the same capacity gates as uploaded objects."""

from __future__ import annotations

import posixpath
import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar

from pyarrow.fs import FileSelector, FileType
from pyiceberg.io.pyarrow import PyArrowFile, PyArrowFileIO

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.iceberg.buffered_stream import BufferedWarehouseStream
from backend.modules.metering.operation import resource_operation
from backend.modules.object_storage.base import StorageUsage
from backend.modules.object_storage.capacity import storage_capacity, storage_release

_output_observer: ContextVar[Callable[[WarehouseFile], None] | None] = ContextVar(
    "lodge_warehouse_output_observer", default=None
)


@contextmanager
def observe_warehouse_outputs(observer: Callable[[WarehouseFile], None]) -> Iterator[None]:
    """Track exact output allocations in this context, including partial writes."""
    token = _output_observer.set(observer)
    try:
        yield
    finally:
        _output_observer.reset(token)


class WarehouseFileIO(PyArrowFileIO):
    def new_input(self, location: str) -> WarehouseFile:
        scheme, netloc, path = self.parse_location(location, self.properties)
        return WarehouseFile(self, location, path, self.fs_by_scheme(scheme, netloc))

    def new_output(self, location: str) -> WarehouseFile:
        output = self.new_input(location)
        observer = _output_observer.get()
        if observer is not None:
            observer(output)
        return output

    def delete(self, location) -> None:
        target = location if isinstance(location, str) else location.location
        file = self.new_input(target)
        with file.operation("delete", enforce=False), file.capacity_release():
            super().delete(location)


class WarehouseFile(PyArrowFile):
    def __init__(self, owner, location, path, fs):
        super().__init__(location=location, path=path, fs=fs)
        self.owner = owner
        _, _, self.root = owner.parse_location(owner.properties["lodge.object-root"])
        _, _, warehouse = owner.parse_location(owner.properties["warehouse"])
        prefix = warehouse.rstrip("/") + "/"
        if not path.startswith(prefix) or ".." in path.split("/"):
            raise ValueError("Iceberg object is outside the configured warehouse")
        namespace = path[len(prefix) :].split("/", 1)[0]
        match = re.fullmatch(r"(?:t_([0-9a-f]{32})__)?p_[0-9a-f]{32}", namespace)
        if not match:
            raise ValueError("Iceberg namespace has no valid storage owner")
        self.tenant_id = uuid.UUID(hex=match[1]) if match[1] else None
        active_tenant = get_tenant_id()
        if active_tenant is not None and active_tenant != self.tenant_id:
            raise ValueError("Iceberg object is outside the current tenant")
        self.warehouse = warehouse

    def operation(self, name, *, enforce=True):
        return resource_operation(
            metric="storage_operations",
            tenant_id=self.tenant_id,
            operation=f"iceberg.{name}",
            enforce=enforce,
        )

    def open(self, seekable=True):
        with self.operation("read"):
            return super().open(seekable=seekable)

    def __len__(self):
        with self.operation("size"):
            return super().__len__()

    def exists(self):
        with self.operation("exists"):
            return super().exists()

    def stored_size_or_none(self) -> int | None:
        # Unmetered: the size belongs to the write or delete it accounts for.
        try:
            return PyArrowFile.__len__(self)
        except FileNotFoundError:
            return None

    def _deployment_max_bytes(self) -> int | None:
        configured = self.owner.properties.get("lodge.deployment-max-storage-bytes")
        return int(configured) if configured is not None else None

    def _tenant_usage_complete(self) -> bool:
        return self.owner.properties.get("lodge.tenant-storage-scoped") == "true"

    def capacity_release(self):
        return storage_release(
            tenant_id=self.tenant_id,
            tenant_usage_complete=self._tenant_usage_complete(),
            stored_bytes=self.stored_size_or_none,
            deployment_max_bytes=self._deployment_max_bytes(),
        )

    def usage(self, tenant_id):
        prefixes = (
            [self.root.rstrip("/") + "/"]
            if tenant_id is None
            else [
                f"{self.root.rstrip('/')}/tenants/{tenant_id}/",
                f"{self.warehouse.rstrip('/')}/t_{tenant_id.hex}__",
            ]
        )
        total = count = 0
        for prefix in prefixes:
            base = prefix.rstrip("/") if prefix.endswith("/") else posixpath.dirname(prefix)
            files = self._filesystem.get_file_info(
                FileSelector(base, recursive=True, allow_not_found=True)
            )
            for item in files:
                name = posixpath.basename(item.path)
                if (
                    item.type == FileType.File
                    and item.path.startswith(prefix)
                    and name not in {".health_probe", "_health_probe"}
                    and not (name.startswith(".") and ".partial" in name)
                ):
                    total += item.size
                    count += 1
        return StorageUsage(backend_type="iceberg_native", total_bytes=total, object_count=count)

    def create(self, overwrite=False):
        stack = ExitStack()
        try:
            stack.enter_context(self.operation("write"))
            if not overwrite:
                # Admission must precede the capacity lock's control checkout.
                # PyArrow calls exists() from create(); dispatching that through
                # this metered wrapper would take a nested control connection.
                stack.enter_context(self.operation("exists"))
            raw_file = PyArrowFile(
                location=self.location,
                path=self._path,
                fs=self._filesystem,
                buffer_size=self._buffer_size,
            )
            if self._path.endswith(".avro"):
                # Manifest merging reads old manifests while its output is
                # open. Hold no capacity connection until those reads finish.
                if not overwrite and raw_file.exists():
                    raise FileExistsError(self.location)

                def commit(buffer):
                    size = buffer.seek(0, 2)
                    buffer.seek(0)
                    with self._write_capacity(overwrite=overwrite, incoming_bytes=size):
                        with raw_file.create(overwrite=overwrite) as output:
                            shutil.copyfileobj(buffer, output, length=1024 * 1024)

                return BufferedWarehouseStream(commit, stack)
            stack.enter_context(self._write_capacity(overwrite=overwrite))
            stream = raw_file.create(overwrite=overwrite)
            return WarehouseStream(stream, stack)
        except BaseException:
            import sys

            stack.__exit__(*sys.exc_info())
            raise

    def _write_capacity(self, *, overwrite: bool, incoming_bytes: int | None = None):
        return storage_capacity(
            tenant_id=self.tenant_id,
            tenant_usage_complete=self._tenant_usage_complete(),
            usage=self.usage,
            incoming_bytes=incoming_bytes,
            existing_bytes=self.stored_size_or_none if overwrite else lambda: None,
            written_bytes=lambda: PyArrowFile.__len__(self),
            deployment_max_bytes=self._deployment_max_bytes(),
        )


class WarehouseStream:
    """Keep admission locks through the complete native write and close."""

    def __init__(self, stream, stack):
        self.stream = stream
        self.stack = stack

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.stream.close()
        except BaseException:
            import sys

            self.stack.__exit__(*sys.exc_info())
            raise
        self.stack.__exit__(exc_type, exc, traceback)

    def close(self):
        if not self.stream.closed:
            self.__exit__(None, None, None)
