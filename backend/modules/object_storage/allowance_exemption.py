"""Let an organization's export of its own data pass its storage allowance.

An organization that has filled its storage still owns that data and must be
able to take it out. Only that export enters :func:`tenant_allowance_exempt`.
The deployment's capacity still applies inside the block, and the write is
still recorded on the organization's gauge so the later delete balances it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_TENANT_ALLOWANCE_EXEMPT: ContextVar[bool] = ContextVar(
    "storage_tenant_allowance_exempt", default=False
)


@contextmanager
def tenant_allowance_exempt() -> Iterator[None]:
    """Admit writes in this block past the organization's storage allowance."""

    token = _TENANT_ALLOWANCE_EXEMPT.set(True)
    try:
        yield
    finally:
        _TENANT_ALLOWANCE_EXEMPT.reset(token)


def tenant_allowance_is_exempt() -> bool:
    """Whether the current write is inside :func:`tenant_allowance_exempt`."""

    return _TENANT_ALLOWANCE_EXEMPT.get()


__all__ = ["tenant_allowance_exempt", "tenant_allowance_is_exempt"]
