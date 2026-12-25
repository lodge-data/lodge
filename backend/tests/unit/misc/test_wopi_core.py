"""Unit tests for the WOPI core helpers (tokens, locks, check_file_info).

These exercise pure helpers — no FastAPI, no DB. The HTTP-level tests
that drive ``backend/api/document_workspaces/wopi.py`` end-to-end live in
``backend/tests/api/test_wopi_endpoints.py``.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.wopi import (
    LockConflict,
    acquire_lock,
    build_check_file_info,
    get_lock,
    mint_session_token,
    refresh_lock,
    release_lock,
    verify_session_token,
)
from backend.core.wopi.tokens import WopiSessionClaims
from backend.models.documents.workspaces import DocumentWorkspace

# ---------------------------------------------------------------------------
# tokens.py
# ---------------------------------------------------------------------------


def _claim_kwargs(**overrides):
    base = {
        "user_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "mode": "write",
        "user_friendly_name": "Alice Researcher",
    }
    base.update(overrides)
    return base


def test_mint_and_verify_round_trip() -> None:
    kwargs = _claim_kwargs()
    token = mint_session_token(**kwargs)
    claims = verify_session_token(token)
    assert claims is not None
    assert claims.user_id == kwargs["user_id"]
    assert claims.project_id == kwargs["project_id"]
    assert claims.workspace_id == kwargs["workspace_id"]
    assert claims.project_branch_id is None
    assert claims.mode == "write"
    assert claims.user_friendly_name == "Alice Researcher"


def test_mint_and_verify_preserves_the_selected_project_branch() -> None:
    kwargs = _claim_kwargs()
    project_branch_id = uuid.uuid4()
    with selected_branch_scope(project_branch_id):
        token = mint_session_token(**kwargs)

    claims = verify_session_token(token)
    assert claims is not None
    assert claims.project_branch_id == project_branch_id


def test_verify_rejects_missing_and_malformed_tokens() -> None:
    assert verify_session_token("") is None
    assert verify_session_token("not-a-jwt") is None


def test_verify_rejects_wrong_typ() -> None:
    """Cross-purpose tokens (auth tokens, realtime tokens) must not
    validate as WOPI session tokens — that's the first line of defense
    if any other JWT secret leaks."""
    from datetime import timedelta

    from backend.core.auth.tokens import create_token

    # Minted with ``typ`` != ``wopi_session`` — must be rejected.
    bogus = create_token(
        {
            "typ": "auth_access",  # wrong type
            "schema_version": 2,
            "sub": str(uuid.uuid4()),
            "project_id": str(uuid.uuid4()),
            "workspace_id": str(uuid.uuid4()),
            "mode": "write",
            "user_friendly_name": "x",
        },
        timedelta(hours=8),
    )
    assert verify_session_token(bogus) is None


def test_verify_rejects_unknown_schema_version() -> None:
    from datetime import timedelta

    from backend.core.auth.tokens import create_token

    bogus = create_token(
        {
            "typ": "wopi_session",
            "schema_version": 999,  # future schema we don't know
            "sub": str(uuid.uuid4()),
            "project_id": str(uuid.uuid4()),
            "workspace_id": str(uuid.uuid4()),
            "mode": "write",
            "user_friendly_name": "x",
        },
        timedelta(hours=8),
    )
    assert verify_session_token(bogus) is None


def test_verify_rejects_unknown_mode() -> None:
    from datetime import timedelta

    from backend.core.auth.tokens import create_token

    bogus = create_token(
        {
            "typ": "wopi_session",
            "schema_version": 2,
            "sub": str(uuid.uuid4()),
            "project_id": str(uuid.uuid4()),
            "workspace_id": str(uuid.uuid4()),
            "mode": "admin",  # not in the literal
            "user_friendly_name": "x",
        },
        timedelta(hours=8),
    )
    assert verify_session_token(bogus) is None


def test_user_friendly_name_truncated_at_128_chars() -> None:
    """The CheckFileInfo response carries this string into Collabora's
    UI; long values would distort cursor labels and overflow tooltips."""
    long_name = "x" * 500
    token = mint_session_token(**_claim_kwargs(user_friendly_name=long_name))
    claims = verify_session_token(token)
    assert claims is not None
    assert len(claims.user_friendly_name) == 128


# ---------------------------------------------------------------------------
# locks.py — exercised via the async_redis fixture (fakeredis).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_acquire_then_get_returns_same_token(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="t1")
    current = await get_lock(file_id=fid)
    assert current is not None
    assert current.token == "t1"


@pytest.mark.asyncio
async def test_acquire_idempotent_with_same_token(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="t1")
    # Same token again should refresh, not conflict.
    again = await acquire_lock(file_id=fid, lock_token="t1")
    assert again.token == "t1"


@pytest.mark.asyncio
async def test_acquire_conflicts_on_different_token(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="held")
    with pytest.raises(LockConflict) as exc:
        await acquire_lock(file_id=fid, lock_token="other")
    assert exc.value.current_token == "held"


@pytest.mark.asyncio
async def test_refresh_lock_conflicts_when_unheld(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    with pytest.raises(LockConflict) as exc:
        await refresh_lock(file_id=fid, lock_token="t1")
    assert exc.value.current_token == ""


@pytest.mark.asyncio
async def test_refresh_lock_conflicts_on_token_mismatch(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="held")
    with pytest.raises(LockConflict) as exc:
        await refresh_lock(file_id=fid, lock_token="other")
    assert exc.value.current_token == "held"


@pytest.mark.asyncio
async def test_release_lock_is_idempotent_on_missing_key(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    # No lock held — release with any token should be a no-op.
    await release_lock(file_id=fid, lock_token="anything")


@pytest.mark.asyncio
async def test_release_lock_conflicts_on_token_mismatch(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="held")
    with pytest.raises(LockConflict) as exc:
        await release_lock(file_id=fid, lock_token="other")
    assert exc.value.current_token == "held"
    # Lock must still be held by the original token.
    current = await get_lock(file_id=fid)
    assert current is not None
    assert current.token == "held"


@pytest.mark.asyncio
async def test_release_lock_drops_when_token_matches(async_redis) -> None:  # noqa: ARG001
    fid = str(uuid.uuid4())
    await acquire_lock(file_id=fid, lock_token="t1")
    await release_lock(file_id=fid, lock_token="t1")
    assert await get_lock(file_id=fid) is None


# ---------------------------------------------------------------------------
# check_file_info.py
# ---------------------------------------------------------------------------


def _workspace_stub(**overrides) -> DocumentWorkspace:
    """Build an in-memory DocumentWorkspace WITHOUT touching the DB."""
    base = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "name": "Research memo",
        "materialized_text": "",
        "legacy_blocknote_json": {},
        "settings_json": {},
        "created_by": uuid.uuid4(),
        "blob_key": "document-workspaces/abc/v1.docx",
        "blob_etag": "v1",
        "format": "docx",
        "size_bytes": 1234,
    }
    base.update(overrides)
    return DocumentWorkspace(**base)


def test_check_file_info_basic_shape() -> None:
    claims = WopiSessionClaims(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_branch_id=None,
        mode="write",
        user_friendly_name="Alice",
        exp=2_000_000_000,
    )
    workspace = _workspace_stub(name="Q4 plan")
    info = build_check_file_info(
        workspace=workspace,
        claims=claims,
        post_message_origin="https://lodge.example.com",
        export_allowed=True,
    )
    assert info["BaseFileName"] == "Q4 plan.docx"
    assert info["Size"] == 1234
    assert info["UserCanWrite"] is True
    assert info["UserCanNotWriteRelative"] is True
    assert info["UserCanRename"] is False
    assert info["SupportsLocks"] is True
    assert info["SupportsGetLock"] is True
    assert info["SupportsUpdate"] is True
    assert info["SupportsRename"] is False
    assert info["SupportsDeleteFile"] is False
    assert info["SupportsExtendedLockLength"] is True
    assert info["PostMessageOrigin"] == "https://lodge.example.com"
    assert info["Version"] == "v1"
    assert info["UserId"] == str(claims.user_id)
    assert info["UserFriendlyName"] == "Alice"


def test_check_file_info_read_mode_disables_write() -> None:
    claims = WopiSessionClaims(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_branch_id=None,
        mode="read",
        user_friendly_name="Reader",
        exp=2_000_000_000,
    )
    workspace = _workspace_stub()
    info = build_check_file_info(
        workspace=workspace,
        claims=claims,
        post_message_origin="https://lodge.example.com",
        export_allowed=True,
    )
    assert info["UserCanWrite"] is False


def test_check_file_info_disables_export_paths_when_export_is_denied() -> None:
    claims = WopiSessionClaims(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_branch_id=None,
        mode="write",
        user_friendly_name="Writer",
        exp=2_000_000_000,
    )
    for allowed in (True, False):
        info = build_check_file_info(
            workspace=_workspace_stub(),
            claims=claims,
            post_message_origin="https://lodge.example.com",
            export_allowed=allowed,
        )
        for flag in ("DisableExport", "HideExportOption", "DisablePrint", "HidePrintOption"):
            assert info[flag] is (not allowed)
        assert info["UserCanWrite"] is True


def test_check_file_info_uses_v0_when_no_etag_set() -> None:
    """Pre-migration workspaces with NULL blob_etag must still produce
    a Version that won't trip Collabora's "Version changed" alarm on
    the very first save."""
    claims = WopiSessionClaims(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_branch_id=None,
        mode="write",
        user_friendly_name="x",
        exp=2_000_000_000,
    )
    workspace = _workspace_stub(blob_etag=None)
    info = build_check_file_info(
        workspace=workspace,
        claims=claims,
        post_message_origin="https://lodge.example.com",
        export_allowed=True,
    )
    assert info["Version"] == "v0"


def test_check_file_info_handles_missing_name() -> None:
    claims = WopiSessionClaims(
        user_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        project_branch_id=None,
        mode="write",
        user_friendly_name="x",
        exp=2_000_000_000,
    )
    workspace = _workspace_stub(name=" ")
    info = build_check_file_info(
        workspace=workspace,
        claims=claims,
        post_message_origin="https://lodge.example.com",
        export_allowed=True,
    )
    # Empty after strip → falls back to "document".
    assert info["BaseFileName"] == "document.docx"
