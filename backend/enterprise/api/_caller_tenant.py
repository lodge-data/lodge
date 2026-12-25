"""The tenant a ``/self`` metering route reads: the caller's own, never a parameter."""

from backend.core.auth.caller_tenant import (
    caller_tenant_id as caller_tenant_id,
)
from backend.core.auth.caller_tenant import (
    caller_tenant_or_none as caller_tenant_or_none,
)

__all__ = ["caller_tenant_id", "caller_tenant_or_none"]
