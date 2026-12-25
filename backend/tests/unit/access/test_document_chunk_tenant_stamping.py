"""Pin DocumentChunk tenancy: chunks never infer tenant from request context."""

from __future__ import annotations

import uuid

import pytest

from backend.core.middleware.tenant_context import _current_tenant_id
from backend.models.documents.documents import DocumentChunk

pytestmark = pytest.mark.unit


def _new_chunk(**fields) -> DocumentChunk:
    defaults = dict(
        document_id=uuid.uuid4(),
        chunk_index=0,
        content="hello",
        token_count=1,
    )
    defaults.update(fields)
    return DocumentChunk(**defaults)


def test_ambient_context_is_ignored() -> None:
    active = uuid.uuid4()
    token = _current_tenant_id.set(active)
    try:
        assert _new_chunk().tenant_id is None
    finally:
        _current_tenant_id.reset(token)


def test_explicit_tenant_id_preserved() -> None:
    ambient = uuid.uuid4()
    explicit = uuid.uuid4()
    token = _current_tenant_id.set(ambient)
    try:
        assert _new_chunk(tenant_id=explicit).tenant_id == explicit
    finally:
        _current_tenant_id.reset(token)


def test_no_context_keeps_null() -> None:
    assert _new_chunk().tenant_id is None


def test_chunk_instances_do_not_track_context_changes() -> None:
    first = uuid.uuid4()
    second = uuid.uuid4()

    token = _current_tenant_id.set(first)
    try:
        chunk_a = _new_chunk()
    finally:
        _current_tenant_id.reset(token)

    token = _current_tenant_id.set(second)
    try:
        chunk_b = _new_chunk()
    finally:
        _current_tenant_id.reset(token)

    assert chunk_a.tenant_id is None
    assert chunk_b.tenant_id is None
