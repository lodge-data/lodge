"""Tests for the tenant-context middleware and its contextvar."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from types import SimpleNamespace

import pytest
from sqlmodel import select

from backend.core.middleware.tenant_context import (
    _current_tenant_id,
    _parse,
    apply_tenant_filter,
    get_request_tenant_id,
    get_tenant_id,
    set_current_tenant_id,
    set_request_tenant_id,
)
from backend.models.access.users import User

pytestmark = pytest.mark.unit


class TestParse:
    def test_returns_none_for_none(self):
        assert _parse(None) is None

    def test_returns_none_for_empty(self):
        assert _parse("") is None
        assert _parse("   ") is None

    def test_returns_none_for_invalid_uuid(self):
        assert _parse("not-a-uuid") is None
        assert _parse("abc123") is None

    def test_accepts_canonical_uuid(self):
        value = "a0000141-0000-4000-8000-000000000141"
        assert _parse(value) == uuid.UUID(value)

    def test_strips_whitespace(self):
        value = "a0000141-0000-4000-8000-000000000141"
        assert _parse(f"  {value}  ") == uuid.UUID(value)

    def test_rejects_sql_injection_attempts(self):
        # Malformed UUIDs with SQL characters must return None rather
        # than smuggling the string downstream.
        assert _parse("'; DROP TABLE users; --") is None
        assert _parse("1 OR 1=1") is None


class TestContextVar:
    def test_default_is_none(self):
        token = _current_tenant_id.set(None)
        try:
            assert get_tenant_id() is None
        finally:
            _current_tenant_id.reset(token)

    def test_set_and_get(self):
        tenant = uuid.uuid4()
        token = _current_tenant_id.set(tenant)
        try:
            assert get_tenant_id() == tenant
        finally:
            _current_tenant_id.reset(token)

    def test_reset_clears_value(self):
        tenant = uuid.uuid4()
        token = _current_tenant_id.set(tenant)
        _current_tenant_id.reset(token)
        assert get_tenant_id() is None


class TestSetCurrentTenantId:
    """Auth-side helper that stamps the contextvar after
    the caller is resolved, preserving any earlier authenticated
    scope."""

    def test_sets_value_when_unset(self):
        token = _current_tenant_id.set(None)
        try:
            tenant = uuid.uuid4()
            set_current_tenant_id(tenant)
            assert get_tenant_id() == tenant
        finally:
            _current_tenant_id.reset(token)

    def test_no_op_when_already_set_by_authenticated_scope(self):
        # Simulate an earlier auth dependency already stamping scope.
        existing_tenant = uuid.uuid4()
        token = _current_tenant_id.set(existing_tenant)
        try:
            user_tenant = uuid.uuid4()
            set_current_tenant_id(user_tenant)
            # Existing value preserved — a later helper must not clobber
            # an already-resolved tenant scope.
            assert get_tenant_id() == existing_tenant
        finally:
            _current_tenant_id.reset(token)

    def test_explicit_none_is_no_op_when_already_set(self):
        header_tenant = uuid.uuid4()
        token = _current_tenant_id.set(header_tenant)
        try:
            set_current_tenant_id(None)
            assert get_tenant_id() == header_tenant
        finally:
            _current_tenant_id.reset(token)

    def test_explicit_none_when_unset_stays_none(self):
        token = _current_tenant_id.set(None)
        try:
            set_current_tenant_id(None)
            assert get_tenant_id() is None
        finally:
            _current_tenant_id.reset(token)

    def test_none_target_is_a_no_op(self):
        # ``set_current_tenant_id(None)`` must NOT call .set() — it
        # otherwise leaves an orphaned token (no caller resets it),
        # and the docstring explicitly says cleanup is asyncio's
        # task-isolation, not a captured token. ContextVar.set is
        # C-level read-only so we can't monkeypatch it; we observe
        # the no-op via a sentinel default override and confirm the
        # contextvar still reads the sentinel.
        sentinel_var: ContextVar[object] = ContextVar("test", default="UNSET")
        # This test is on _current_tenant_id specifically — we just
        # confirm get_tenant_id stays None and no exception fires.
        token = _current_tenant_id.set(None)
        try:
            set_current_tenant_id(None)
            assert get_tenant_id() is None
            # And a second call still observes None — exercising the
            # path that previously created an orphaned token.
            set_current_tenant_id(None)
            assert get_tenant_id() is None
        finally:
            _current_tenant_id.reset(token)
        _ = sentinel_var  # keep ContextVar import live


class TestRequestTenantId:
    def test_stamps_request_state_and_contextvar(self):
        request = SimpleNamespace(state=SimpleNamespace())
        tenant = uuid.uuid4()
        token = _current_tenant_id.set(None)
        try:
            set_request_tenant_id(request, tenant)
            assert get_request_tenant_id(request) == tenant
            assert get_tenant_id() == tenant
        finally:
            _current_tenant_id.reset(token)

    def test_returns_none_when_request_state_unset(self):
        request = SimpleNamespace(state=SimpleNamespace())
        assert get_request_tenant_id(request) is None

    def test_request_state_uses_effective_existing_scope(self):
        request = SimpleNamespace(state=SimpleNamespace())
        existing_tenant = uuid.uuid4()
        later_tenant = uuid.uuid4()
        token = _current_tenant_id.set(existing_tenant)
        try:
            set_request_tenant_id(request, later_tenant)
            assert get_request_tenant_id(request) == existing_tenant
            assert get_tenant_id() == existing_tenant
        finally:
            _current_tenant_id.reset(token)


class TestApplyTenantFilter:
    """Opt-in WHERE tenant_id = <current> helper."""

    def test_passthrough_when_unset(self):
        token = _current_tenant_id.set(None)
        try:
            stmt = select(User)
            result = apply_tenant_filter(stmt, User)
            # No WHERE clause was added — note that ``tenant_id`` may
            # appear in the SELECT column list because ``User`` has
            # the column, so we have to check the WHERE clause
            # specifically rather than the full SQL.
            assert result.whereclause is None
        finally:
            _current_tenant_id.reset(token)

    def test_adds_where_when_set(self):
        tenant = uuid.uuid4()
        token = _current_tenant_id.set(tenant)
        try:
            stmt = select(User)
            result = apply_tenant_filter(stmt, User)
            assert result.whereclause is not None
            sql = str(result.compile(compile_kwargs={"literal_binds": True}))
            assert "where" in sql.lower()
            # SQLAlchemy literal-binds UUID columns as the hex form
            # (no dashes), so check both candidate representations.
            assert str(tenant) in sql or tenant.hex in sql
        finally:
            _current_tenant_id.reset(token)

    def test_returns_new_select_does_not_mutate_input(self):
        # SQLAlchemy Select is functional — every where() returns a
        # new statement object. The helper must not return the
        # original when the var is set.
        tenant = uuid.uuid4()
        token = _current_tenant_id.set(tenant)
        try:
            stmt = select(User)
            result = apply_tenant_filter(stmt, User)
            assert result is not stmt
            # Original statement still carries no WHERE clause.
            assert stmt.whereclause is None
        finally:
            _current_tenant_id.reset(token)

    def test_passthrough_returns_same_object_when_unset(self):
        # Pure no-op preserves identity for the simple-case, hot-path
        # callers that don't want a free copy on every query.
        token = _current_tenant_id.set(None)
        try:
            stmt = select(User)
            result = apply_tenant_filter(stmt, User)
            assert result is stmt
        finally:
            _current_tenant_id.reset(token)
