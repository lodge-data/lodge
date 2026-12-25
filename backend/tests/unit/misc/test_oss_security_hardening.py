"""Regression tests for pre-OSS security hardening guards."""

from __future__ import annotations

import io
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("share_net", ["0", "1"])
@pytest.mark.parametrize("private_network", [False, True])
def test_bwrap_command_always_drops_all_capabilities(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    share_net: str,
    private_network: bool,
) -> None:
    from backend.core.sandbox import bubblewrap

    monkeypatch.setenv(bubblewrap.SHARE_CONTAINER_NET_ENV, share_net)
    cmd = bubblewrap.bwrap_command(
        "/usr/bin/bwrap",
        ["python", "script.py"],
        writable_root=tmp_path,
        workdir=tmp_path,
        private_network=private_network,
    )
    cap_idx = cmd.index("--cap-drop")
    assert cmd[cap_idx + 1] == "ALL"


def test_client_address_ignores_x_real_ip_unless_proxy_headers_trusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api import client_address as mod

    req = SimpleNamespace(
        headers={"x-real-ip": "203.0.113.99"},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    monkeypatch.setattr(mod.settings, "trust_proxy_headers", False)
    assert mod.client_address(req) == "127.0.0.1"

    monkeypatch.setattr(mod.settings, "trust_proxy_headers", True)
    assert mod.client_address(req) == "203.0.113.99"


@pytest.mark.parametrize(
    ("addr", "expected_unsafe"),
    [
        ("100.64.0.1", True),
        ("::ffff:127.0.0.1", True),
        ("64:ff9b::169.254.169.254", True),
        ("0.0.0.0", True),
        ("169.254.169.254", True),
        ("93.184.216.34", False),
    ],
)
def test_webhook_is_unsafe_ip_uses_full_egress_blocklist(
    addr: str, expected_unsafe: bool
) -> None:
    from backend.modules.webhooks.dispatcher_security import _is_unsafe_ip

    assert _is_unsafe_ip(addr) is expected_unsafe


def test_microsoft_identity_owns_email_rejects_personal_account_on_external_domain() -> None:
    from backend.core.auth.microsoft.entra_tokens import (
        PERSONAL_ACCOUNT_TENANT_ID,
        MicrosoftIdentity,
    )

    personal_external = MicrosoftIdentity(
        tenant_id=PERSONAL_ACCOUNT_TENANT_ID,
        object_id="oid-1",
        display_name="Former Employee",
        email="alice@acme.example",
        verified_email="alice@acme.example",
    )
    assert personal_external.owns_email is False

    personal_outlook = MicrosoftIdentity(
        tenant_id=PERSONAL_ACCOUNT_TENANT_ID,
        object_id="oid-2",
        display_name="Personal User",
        email="alice@outlook.com",
        verified_email="alice@outlook.com",
    )
    assert personal_outlook.owns_email is True

    work_verified = MicrosoftIdentity(
        tenant_id="11111111-2222-3333-4444-555555555555",
        object_id="oid-3",
        display_name="Work User",
        email="alice@acme.example",
        verified_email="alice@acme.example",
    )
    assert work_verified.owns_email is True


def test_site_model_archive_enforces_actual_decompressed_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.ontology.geo import site_model_archive as mod

    buf = io.BytesIO()
    tileset = '{"asset":{"version":"1.1"},"root":{"content":{"uri":"a.glb"}}}'
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("tileset.json", tileset)
        zf.writestr("a.glb", b"A" * 4096)

    monkeypatch.setattr(mod, "MAX_EXPANDED_BYTES", 512)
    with pytest.raises(mod.SiteModelArchiveError, match="exceeds 256 MB"):
        mod.validate_site_model_archive(buf.getvalue())


@pytest.mark.asyncio
async def test_oidc_provider_validate_access_token_reloads_live_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.auth.base import AuthUser
    from backend.enterprise.auth.oidc import provider as mod

    uid = uuid.uuid4()
    token_user = AuthUser(
        user_id=str(uid),
        email="admin@acme.example",
        display_name="Admin",
        is_admin=True,
        tenant_id=None,
    )

    async def _fake_validate(_token: str) -> AuthUser:
        return token_user

    monkeypatch.setattr(mod.tokens, "validate_access_token", _fake_validate)

    deactivated = SimpleNamespace(
        id=uid,
        email="admin@acme.example",
        display_name="Admin",
        is_admin=True,
        is_active=False,
        tenant_id=None,
        force_password_change=False,
    )

    class _FakeSession:
        def __init__(self, row):
            self._row = row

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, _model, _pk):
            return self._row

    oidc_inactive = mod.OIDCAuthProvider(lambda: _FakeSession(deactivated))
    assert await oidc_inactive.validate_access_token("tok") is None

    demoted = SimpleNamespace(**{**deactivated.__dict__, "is_active": True, "is_admin": False})
    oidc_demoted = mod.OIDCAuthProvider(lambda: _FakeSession(demoted))
    live = await oidc_demoted.validate_access_token("tok")
    assert live is not None
    assert live.is_admin is False


def test_firecrawl_custom_base_url_blocks_private_ssrf_targets() -> None:
    from backend.core.connectors.sources.firecrawl.config import (
        FirecrawlConfigError,
        _normalize_base_url,
    )

    for bad in (
        "http://169.254.169.254/latest/meta-data",
        "http://127.0.0.1:6379",
        "http://10.0.0.5:8000",
    ):
        with pytest.raises(FirecrawlConfigError, match="not allowed"):
            _normalize_base_url(bad)


def test_audit_streaming_blocks_cross_tenant_and_null_tenant_leakage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.workers.audit import streaming as mod

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    event_id = uuid.uuid4()

    event_b = SimpleNamespace(
        id=event_id,
        tenant_id=tenant_b,
        event_type="auth.login.succeeded",
        outcome="success",
        created_at=None,
        actor_user_id=uuid.uuid4(),
        actor_email="alice@tenant-b.example",
        target_type="user",
        target_id="u1",
        ip_address="198.51.100.1",
        details={},
    )
    dest_a = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_a,
        kind="webhook",
        event_filter=["auth."],
    )
    dest_b = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_b,
        kind="webhook",
        event_filter=["auth."],
    )

    delivered_to: list[uuid.UUID] = []

    class _FakeResult:
        def scalars(self):
            return self

        def all(self):
            # Simulate an un-filtered query returning both tenants' destinations
            # to verify the defense-in-depth tenant_id check in deliver_event.
            return [dest_a, dest_b]

    class _FakeSession:
        def __init__(self, _engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, _model, _pk):
            return event_b

        def execute(self, _stmt):
            return _FakeResult()

    monkeypatch.setattr(mod, "audit_destinations_entitled", lambda: True)
    monkeypatch.setattr(mod, "_get_engine", lambda: object())
    monkeypatch.setattr(mod, "Session", _FakeSession)
    monkeypatch.setattr(mod, "tenant_plan_includes", lambda _s, _t, _f: True)
    monkeypatch.setattr(mod, "format_audit_delivery", lambda *_a, **_kw: b"{}")
    monkeypatch.setattr(
        mod,
        "_deliver_to_destination",
        lambda _s, dest, _body, _etype: delivered_to.append(dest.tenant_id),
    )

    mod.deliver_event(str(event_id))
    assert delivered_to == [tenant_b]


def test_foundry_operator_rejects_non_system_admin_imperatively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from backend.core.auth.base import AuthUser
    from backend.enterprise import foundry_access as mod

    monkeypatch.setattr(mod.settings, "internal_control_plane_enabled", True)
    regular_user = AuthUser(
        user_id=str(uuid.uuid4()),
        email="user@acme.example",
        display_name="User",
        is_admin=False,
        tenant_id=uuid.uuid4(),
    )
    with pytest.raises(HTTPException) as exc:
        mod.require_foundry_operator(regular_user)
    assert exc.value.status_code == 403


def test_runner_service_rejects_out_of_bounds_and_symlink_job_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend.core.sandbox import runner_service

    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    job_root = jobs_dir / "job-1" / "root"
    job_root.mkdir(parents=True)
    symlink_root = jobs_dir / "symlink-root"
    symlink_root.symlink_to(outside)

    monkeypatch.setenv(runner_service.JOBS_DIR_ENV, str(jobs_dir))

    with pytest.raises(ValueError, match="inside jobs_dir"):
        runner_service._validated_job_paths(str(outside), str(outside))
    with pytest.raises(ValueError, match="inside jobs_dir"):
        runner_service._validated_job_paths(str(jobs_dir), str(jobs_dir))
    with pytest.raises(ValueError, match="symlinks"):
        runner_service._validated_job_paths(str(symlink_root), str(symlink_root))
    with pytest.raises(ValueError, match="inside writable_root"):
        runner_service._validated_job_paths(str(job_root), str(outside))
    assert runner_service._validated_job_paths(str(job_root), str(job_root)) == (
        job_root.resolve(),
        job_root.resolve(),
    )


def test_run_python_session_executor_refuses_symlinks(tmp_path: Path) -> None:
    from backend.core.agent.run_python import session_executor

    workdir = tmp_path / "work"
    workdir.mkdir()
    secret = tmp_path / "host_secret.txt"
    secret.write_text("top-secret", encoding="utf-8")
    link = workdir / "leak.txt"
    link.symlink_to(secret)

    with pytest.raises(ValueError, match="symlinks are not allowed"):
        session_executor.resolve_session_file(workdir, "leak.txt")
    assert "leak.txt" not in session_executor._snapshot(workdir)

    with pytest.raises(OSError):
        session_executor._read_text_nofollow(link)


def test_rss_atom_blocks_cgnat_and_mapped_ipv6() -> None:
    from backend.core.connectors.sources.rss_atom.config import _is_safe_feed_url

    for bad_ip in ("100.64.0.1", "::ffff:127.0.0.1", "64:ff9b::169.254.169.254"):
        safe, _reason = _is_safe_feed_url(
            "https://feed.example/rss.xml",
            resolver=lambda _host, ip=bad_ip: [ip],
        )
        assert safe is False


def test_require_holder_authority_blocks_admin_for_sealed_marking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.permissions.data_access import authority as mod

    project_id = uuid.uuid4()
    dim_id = uuid.uuid4()
    key_id = uuid.uuid4()
    group_id = uuid.uuid4()
    admin_id = uuid.uuid4()

    class _FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

        def __iter__(self):
            return iter(self._rows)

    class _FakeSession:
        def execute(self, stmt, _params=None):
            sql = str(stmt)
            if "FROM access_key_authorities a" in sql:
                return _FakeResult([(project_id, dim_id, key_id, True, False, False)])
            if "FROM access_rules" in sql:
                return _FakeResult([])
            if "FROM access_dimensions" in sql:
                return _FakeResult([(dim_id, "marking", "Top Secret")])
            if "FROM access_key_authorities" in sql:
                return _FakeResult([])
            raise AssertionError(f"Unexpected SQL: {sql}")

    monkeypatch.setattr(mod, "user_groups", lambda _s, _p, _u: set())
    monkeypatch.setattr(mod, "user_roles", lambda _s, _p, _u: set())

    with pytest.raises(mod.AuthorityRequired, match="Top Secret"):
        mod.require_holder_authority(
            _FakeSession(),  # type: ignore[arg-type]
            holder_kind="group",
            holder_id=group_id,
            actor_user_id=admin_id,
            actor_is_admin=True,
        )


@pytest.mark.asyncio
async def test_project_branch_middleware_skips_lookup_without_verified_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta

    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    from backend.core.auth.tokens import create_auth_token
    from backend.core.middleware import project_branch_context as mod

    called: list[uuid.UUID] = []
    monkeypatch.setattr(
        mod,
        "branch_project_and_status",
        lambda bid: called.append(bid) or None,
    )
    monkeypatch.setattr(mod, "_verify_api_key_sync", lambda _tok: False)

    middleware = mod.ProjectBranchContextMiddleware(app=lambda *_a: None)  # type: ignore[arg-type]

    async def _ok(_req):
        return PlainTextResponse("ok")

    def _make_request(headers: list[tuple[bytes, bytes]]) -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/projects/00000000-0000-0000-0000-000000000001/files",
                "query_string": b"",
                "headers": headers,
            }
        )

    branch_id = str(uuid.uuid4()).encode()
    # 1. Missing credentials
    resp = await middleware.dispatch(_make_request([(b"x-lodge-branch-id", branch_id)]), _ok)
    assert resp.status_code == 200
    assert called == []

    # 2. Forged Bearer token
    resp = await middleware.dispatch(
        _make_request(
            [(b"x-lodge-branch-id", branch_id), (b"authorization", b"Bearer forged.jwt")]
        ),
        _ok,
    )
    assert resp.status_code == 200
    assert called == []

    # 3. Forged API key
    resp = await middleware.dispatch(
        _make_request([(b"x-lodge-branch-id", branch_id), (b"x-api-key", b"exk_invalid")]),
        _ok,
    )
    assert resp.status_code == 200
    assert called == []

    # 4. Valid signed JWT reaches branch lookup
    valid_jwt = create_auth_token({"sub": str(uuid.uuid4())}, timedelta(minutes=5))
    resp = await middleware.dispatch(
        _make_request(
            [
                (b"x-lodge-branch-id", branch_id),
                (b"authorization", f"Bearer {valid_jwt}".encode()),
            ]
        ),
        _ok,
    )
    assert resp.status_code == 404
    assert len(called) == 1


def test_guest_provider_token_can_refuse_email_linking_for_shared_secret() -> None:
    from backend.modules.guests import identity as mod

    tenant_id = uuid.uuid4()
    invited = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="victim@partner.example",
        disabled_at=None,
    )
    created: list[object] = []

    class _FakeExec:
        def __init__(self, first_val):
            self._first_val = first_val

        def first(self):
            return self._first_val

    class _FakeSession:
        def exec(self, _stmt):
            # If _guest_by_email were called, it would return the invited guest.
            return _FakeExec(invited)

        def add(self, obj):
            created.append(obj)

        def flush(self):
            pass

    guest, identity, was_created = mod._create(
        _FakeSession(),  # type: ignore[arg-type]
        tenant_id=tenant_id,
        issuer="publication:pub-1:https://idp.example",
        subject="sub-123",
        stored_claims={},
        token_claims={
            "email": "victim@partner.example",
            "email_verified": True,
            "name": "Attacker",
        },
        email="victim@partner.example",
        allow_email_link=False,
    )
    assert was_created is True
    assert guest.id != invited.id
    assert guest.email is None
    assert identity.issuer == "publication:pub-1:https://idp.example"


def test_spend_gate_metered_quota_fails_closed_in_community_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core import enterprise_hooks
    from backend.core.ops import spend_gate

    quota_row = SimpleNamespace(metric="compute_ms", period="monthly", limit_value=100)

    class _FakeExec:
        def all(self):
            return [quota_row]

    class _FakeSession:
        def exec(self, _stmt):
            return _FakeExec()

    monkeypatch.setattr(spend_gate.settings, "metering_enabled", True)
    monkeypatch.setattr(enterprise_hooks, "enterprise_enabled", lambda: False)

    with pytest.raises(spend_gate.SpendLimitExceededError) as exc:
        spend_gate.assert_metered_quota(
            _FakeSession(),  # type: ignore[arg-type]
            tenant_id=uuid.uuid4(),
            metric="compute_ms",
        )
    assert exc.value.refusal.scope == "quota_configuration"
