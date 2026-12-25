"""HTTP authentication must reject inactive owners and mismatched key tenants."""

from contextlib import nullcontext

import pytest

from backend.api.auth.api_key_principal import _resolve_api_key_user_sync
from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service_tokens import generate_plaintext, hash_key

pytestmark = pytest.mark.contract


@pytest.mark.parametrize("state", ["active", "inactive", "tenant-mismatch", "legacy-key"])
def test_api_key_checks_current_human_owner(db_session, project, normal_user, monkeypatch, state):
    from backend.core.db import session as sessions

    normal_user.tenant_id = project.tenant_id if state != "tenant-mismatch" else None
    normal_user.is_active = state != "inactive"
    db_session.add(normal_user)
    plaintext = generate_plaintext()
    db_session.add(
        ApiKey(
            tenant_id=None if state == "legacy-key" else project.tenant_id,
            user_id=normal_user.id,
            created_by=normal_user.id,
            name="Owner lifecycle",
            key_hash=hash_key(plaintext),
            key_prefix=plaintext[:8],
        )
    )
    db_session.commit()
    monkeypatch.setattr(sessions, "get_control_session", lambda: nullcontext(db_session))
    result = _resolve_api_key_user_sync(plaintext)
    assert (result is not None) == (state in {"active", "legacy-key"})


@pytest.mark.parametrize("state", ["active", "inactive", "tenant-mismatch"])
def test_api_key_checks_current_service_owner(db_session, project, normal_user, monkeypatch, state):
    from datetime import datetime, timezone

    from backend.core.db import session as sessions
    from backend.models.access.service_accounts import ServiceAccount

    account = ServiceAccount(
        tenant_id=project.tenant_id if state != "tenant-mismatch" else None,
        name="Lifecycle service",
        created_by=normal_user.id,
        deactivated_at=datetime.now(timezone.utc) if state == "inactive" else None,
    )
    db_session.add(account)
    db_session.flush()
    plaintext = generate_plaintext()
    db_session.add(
        ApiKey(
            tenant_id=project.tenant_id,
            service_account_id=account.id,
            created_by=normal_user.id,
            name="Service lifecycle",
            key_hash=hash_key(plaintext),
            key_prefix=plaintext[:8],
        )
    )
    db_session.commit()
    monkeypatch.setattr(sessions, "get_control_session", lambda: nullcontext(db_session))
    assert (_resolve_api_key_user_sync(plaintext) is not None) == (state == "active")
