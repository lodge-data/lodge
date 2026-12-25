from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.scripts.seeds import seed as seed_script


def test_seed_creates_local_admin_without_tenant(monkeypatch, capsys) -> None:
    monkeypatch.setenv("LODGE_SEED_ADMIN_PASSWORD", "supplied-admin-password")
    monkeypatch.delenv("LODGE_SEED_USER_PASSWORD", raising=False)
    tenant = SimpleNamespace(id=uuid.uuid4())
    user_calls: list[dict[str, object]] = []

    class FakeSession:
        def __init__(self, engine: object) -> None:
            self.engine = engine

        def __enter__(self) -> "FakeSession":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def commit(self) -> None:
            return None

        def exec(self, statement: object) -> SimpleNamespace:
            return SimpleNamespace(first=lambda: None)

    def fake_get_or_create_user(session: FakeSession, **kwargs: object) -> SimpleNamespace:
        user_calls.append(kwargs)
        return SimpleNamespace(id=uuid.uuid4(), tenant_id=kwargs["tenant_id"])

    monkeypatch.setattr(seed_script, "create_engine", lambda *args, **kwargs: object())
    monkeypatch.setattr(seed_script, "Session", FakeSession)
    monkeypatch.setattr(seed_script, "_get_or_create_tenant", lambda session: tenant)
    monkeypatch.setattr(seed_script, "_get_or_create_user", fake_get_or_create_user)
    monkeypatch.setattr(
        seed_script,
        "_get_or_create_project",
        lambda *args, **kwargs: SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant.id),
    )
    monkeypatch.setattr(
        seed_script,
        "_get_or_create_group",
        lambda *args, **kwargs: SimpleNamespace(id=uuid.uuid4()),
    )
    monkeypatch.setattr(seed_script, "add_group_member", lambda *args, **kwargs: None)
    monkeypatch.setattr(seed_script, "grant_group_role", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        seed_script,
        "_add_project_member_if_possible",
        lambda *args, **kwargs: None,
    )

    seed_script.seed()

    admin_call = user_calls[0]
    dev_user_calls = user_calls[1:]
    assert admin_call["email"] == seed_script.ADMIN_EMAIL
    assert admin_call["is_admin"] is True
    assert admin_call["tenant_id"] is None
    assert dev_user_calls
    assert all(call["tenant_id"] == tenant.id for call in dev_user_calls)

    # A supplied password is used; the one left unset is random and printed.
    output = capsys.readouterr().out
    assert admin_call["password"] == "supplied-admin-password"
    [user_password] = {call["password"] for call in dev_user_calls}
    assert len(user_password) >= 20
    assert f"Dev password:   {user_password}" in output
