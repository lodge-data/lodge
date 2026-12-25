"""Auth context helpers for the GraphQL gateway."""

from __future__ import annotations

import uuid
from typing import Optional

from strawberry.fastapi import BaseContext

from backend.api.auth import get_current_user
from backend.core.auth.base import AuthUser


class GraphQLContext(BaseContext):
    def __init__(self, *, user: AuthUser) -> None:
        super().__init__()
        self.user = user


def build_context_getter():
    from fastapi import Depends

    async def context_getter(
        user: AuthUser = Depends(get_current_user),
    ) -> GraphQLContext:
        return GraphQLContext(user=user)

    return context_getter


def tenant_scope(user: AuthUser) -> Optional[uuid.UUID]:
    if user.is_admin:
        return None
    return user.tenant_id


__all__ = ["GraphQLContext", "build_context_getter", "tenant_scope"]
