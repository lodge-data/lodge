from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

import backend.scripts.ops.register_managed_platform_model as registration
from backend.core.middleware.tenant_context import get_tenant_id

pytestmark = pytest.mark.unit


def test_registration_scopes_storage_and_enqueue_to_project_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id)
    actor = SimpleNamespace(id=uuid.uuid4(), is_admin=True, tenant_id=None)
    model = SimpleNamespace(id=uuid.uuid4(), name="Lodge M3 Resolution")
    deployment = SimpleNamespace(id=uuid.uuid4(), status="queued")
    session = MagicMock()
    session.exec.return_value.first.return_value = deployment
    observed: list[tuple[str, uuid.UUID | None]] = []

    def fake_persist(_spec: object) -> None:
        observed.append(("evidence", get_tenant_id()))

    def fake_import(*args: object, **kwargs: object) -> object:
        observed.append(("import", get_tenant_id()))
        return model

    def fake_enqueue(deployment_id: uuid.UUID) -> None:
        assert deployment_id == deployment.id
        observed.append(("enqueue", get_tenant_id()))

    monkeypatch.setattr(registration, "import_managed_model", fake_import)
    monkeypatch.setattr(registration, "_persist_managed_evidence", fake_persist)
    monkeypatch.setattr(registration, "dispatch_model_deployment", fake_enqueue)
    monkeypatch.setattr(registration, "authorize_registration", lambda *_: actor)

    result = registration._register_managed_model(
        session,
        project=project,
        actor=actor,
        spec=MagicMock(),
    )

    assert result == (model, deployment)
    assert observed == [
        ("evidence", tenant_id),
        ("import", tenant_id),
        ("enqueue", tenant_id),
    ]
    assert get_tenant_id() is None
    session.commit.assert_called_once_with()
    assert session.refresh.call_args_list == [call(model), call(deployment)]


def test_persist_managed_evidence_writes_canonical_json_and_rejects_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = MagicMock()
    storage.exists.side_effect = [False, True]
    storage.get.return_value = b'{"python":"3.12"}'
    monkeypatch.setattr(registration, "get_object_storage", lambda: storage)
    spec = SimpleNamespace(
        manifest_key="platform-models/m3/manifest.json",
        manifest={"files": [{"path": "model.safetensors", "size": 9}]},
        environment_lock_key="platform-models/m3/environment-lock.json",
        environment_lock={"python": "3.12"},
    )

    registration._persist_managed_evidence(spec)

    storage.put.assert_called_once_with(
        "platform-models/m3/manifest.json",
        b'{"files":[{"path":"model.safetensors","size":9}]}',
        content_type="application/json",
    )

    storage.exists.side_effect = None
    storage.exists.return_value = True
    storage.get.return_value = b'{"python":"3.11"}'
    with pytest.raises(SystemExit, match="already has different content"):
        registration._persist_managed_evidence(spec)
