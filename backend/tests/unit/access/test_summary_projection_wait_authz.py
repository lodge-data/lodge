"""A cold projection must not retain a revoked project grant while waiting."""

import asyncio
import uuid

import pytest
from fastapi import HTTPException

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.authz import resolver
from backend.core.authz.memo import authz_memo_scope
from backend.modules.ontology.timeseries import summary_projection_wait as wait


def test_cold_projection_rechecks_membership_after_wait(monkeypatch):
    project = uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="viewer@example.test", display_name="Viewer")
    grant = resolver.ProjectAuthz(
        project_id=project,
        capabilities=frozenset({"ontology.data.read"}),
        role_keys=("viewer",),
        role_ids=(),
        public_label="viewer",
        source="direct",
    )
    revoked = False
    calls = 0

    def resolve(*_args, **_kwargs):
        return None if revoked else grant

    async def complete(_context):
        nonlocal revoked
        revoked = True
        return True

    monkeypatch.setattr(resolver, "_resolve_uncached", resolve)
    monkeypatch.setattr(wait, "wait_for_summary_projection", complete)

    @wait.wait_for_cold_summary_projection
    def route():
        nonlocal calls
        verify_project_capability(None, project, user, "ontology.data.read")  # type: ignore[arg-type]
        calls += 1
        if calls == 1:
            raise wait.SummaryProjectionCold(object())
        return "private"

    with authz_memo_scope(), pytest.raises(HTTPException) as refused:
        asyncio.run(route())
    assert refused.value.status_code == 404
    assert calls == 1
