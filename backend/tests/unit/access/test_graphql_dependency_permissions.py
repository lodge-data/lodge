"""The GraphQL dependency must fail closed on awaitable permission decisions."""

from collections.abc import Awaitable, Generator
from typing import Any

import pytest
import strawberry
from strawberry.permission import BasePermission


class DeniedAwaitable(Awaitable[bool]):
    def __await__(self) -> Generator[Any, None, bool]:
        yield from ()
        return False


class DenyViaAwaitable(BasePermission):
    message = "Permission denied"

    def has_permission(self, source: Any, info: Any, **kwargs: Any) -> Awaitable[bool]:
        return DeniedAwaitable()


@pytest.mark.asyncio
async def test_awaitable_permission_never_runs_protected_sync_resolver() -> None:
    calls: list[str] = []

    @strawberry.type
    class Query:
        @strawberry.field(permission_classes=[DenyViaAwaitable])
        def protected_value(self) -> str:
            calls.append("executed")
            return "protected"

    schema = strawberry.Schema(query=Query)
    for result in (
        schema.execute_sync("{ protectedValue }"),
        await schema.execute("{ protectedValue }"),
    ):
        assert result.errors
        assert result.data is None
    assert calls == []


@pytest.mark.asyncio
async def test_awaitable_denial_also_blocks_async_resolver() -> None:
    calls: list[str] = []

    @strawberry.type
    class Query:
        @strawberry.field(permission_classes=[DenyViaAwaitable])
        async def protected_value(self) -> str:
            calls.append("executed")
            return "protected"

    result = await strawberry.Schema(query=Query).execute("{ protectedValue }")
    assert result.errors
    assert result.data is None
    assert calls == []


def test_ordinary_boolean_permission_remains_usable() -> None:
    class Allowed(BasePermission):
        def has_permission(self, source: Any, info: Any, **kwargs: Any) -> bool:
            return True

    @strawberry.type
    class Query:
        @strawberry.field(permission_classes=[Allowed])
        def permitted_value(self) -> str:
            return "permitted"

    result = strawberry.Schema(query=Query).execute_sync("{ permittedValue }")
    assert result.errors is None
    assert result.data == {"permittedValue": "permitted"}
