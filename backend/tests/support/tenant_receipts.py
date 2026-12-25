"""Enter a route's tenant capability read the way the request dependency does."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from backend.core.middleware.tenant_read_context import get_tenant_read, set_tenant_read
from backend.modules.permissions.data_access.tenant_read import enter_tenant_capability_read


@contextmanager
def reading_as(person: uuid.UUID, capability: str) -> Iterator[None]:
    """Every transaction opened inside registers the person's receipt, as a route's does."""
    previous = get_tenant_read()
    enter_tenant_capability_read(person, capability)
    try:
        yield
    finally:
        set_tenant_read(previous)
