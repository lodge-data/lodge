"""Avatar validation and key derivation.

Storage and route behaviour are covered by integration tests; these pin the
rules that decide whether bytes are accepted at all, and the key shape that
makes re-uploading overwrite rather than accumulate.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

import pytest

from backend.modules.assets.avatars import (
    MAX_AVATAR_BYTES,
    AvatarError,
    avatar_object_key,
    avatar_serve_url,
    validate_avatar_bytes,
)

TENANT = uuid.UUID("00000000-0000-4000-8000-000000000001")
ASSET = uuid.UUID("11111111-1111-4111-8111-111111111111")


class TestValidateAvatarBytes:
    @pytest.mark.parametrize(
        "content_type",
        ["image/png", "image/jpeg", "image/webp", "image/svg+xml", "image/gif"],
    )
    def test_accepts_formats_a_browser_renders_inline(self, content_type: str) -> None:
        validate_avatar_bytes(b"payload", content_type)

    @pytest.mark.parametrize(
        "content_type",
        ["text/html", "application/pdf", "video/mp4", "application/octet-stream", ""],
    )
    def test_rejects_anything_else_as_415(self, content_type: str) -> None:
        with pytest.raises(AvatarError) as caught:
            validate_avatar_bytes(b"payload", content_type)
        assert caught.value.status_code == 415

    def test_rejects_an_empty_file(self) -> None:
        with pytest.raises(AvatarError) as caught:
            validate_avatar_bytes(b"", "image/png")
        assert caught.value.status_code == 422

    def test_rejects_an_oversize_file_as_413(self) -> None:
        with pytest.raises(AvatarError) as caught:
            validate_avatar_bytes(b"x" * (MAX_AVATAR_BYTES + 1), "image/png")
        assert caught.value.status_code == 413

    def test_reports_the_type_problem_before_the_size_problem(self) -> None:
        # A 40 MB video should be told it is the wrong sort of thing, not
        # merely that it is large -- shrinking it would not help.
        with pytest.raises(AvatarError) as caught:
            validate_avatar_bytes(b"x" * (MAX_AVATAR_BYTES + 1), "video/mp4")
        assert caught.value.status_code == 415

    def test_accepts_exactly_the_limit(self) -> None:
        validate_avatar_bytes(b"x" * MAX_AVATAR_BYTES, "image/png")


class TestKeys:
    def test_key_is_stable_so_reupload_overwrites(self) -> None:
        first = avatar_object_key(TENANT, "entity", ASSET)
        second = avatar_object_key(TENANT, "entity", ASSET)
        assert first == second

    def test_key_separates_tenants(self) -> None:
        other = uuid.UUID("00000000-0000-4000-8000-000000000002")
        assert avatar_object_key(TENANT, "entity", ASSET) != avatar_object_key(
            other, "entity", ASSET
        )

    def test_key_separates_kinds_sharing_an_id(self) -> None:
        # Asset ids are only unique within a kind, so the kind must be part of
        # the key or a datatable could overwrite an entity's image.
        assert avatar_object_key(TENANT, "entity", ASSET) != avatar_object_key(
            TENANT, "datatable", ASSET
        )

    def test_key_separates_branches_and_keeps_mains(self) -> None:
        # An asset keeps its id on a branch: without the branch in the key, a
        # branch upload overwrote the bytes Main serves.
        branch = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
        main = avatar_object_key(TENANT, "entity", ASSET)
        assert main == f"asset-avatars/{TENANT}/entity/{ASSET}"
        assert avatar_object_key(TENANT, "entity", ASSET, branch) != main

    def test_null_tenant_gets_a_stable_prefix(self) -> None:
        assert avatar_object_key(None, "entity", ASSET).startswith("asset-avatars/shared/")

    def test_serve_url_addresses_the_asset_not_the_storage_key(self) -> None:
        # The URL must not leak where bytes live, so storage can move without
        # rewriting rows or invalidating links.
        url = avatar_serve_url("entity", ASSET)
        assert url == f"/api/assets/entity/{ASSET}/avatar"


class TestServedContentIsInert:
    """An avatar is caller-supplied content served from Lodge's own origin."""

    def test_svg_is_in_the_allowlist_so_the_response_must_be_inert(self) -> None:
        # If SVG is ever removed from the allowlist these headers become
        # belt-and-braces; while it is allowed they are load-bearing, because
        # navigating straight to the serve URL renders the file as a document.
        validate_avatar_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")

    def test_serve_route_sets_sandbox_csp_and_nosniff(self) -> None:
        import inspect

        from backend.api.assets import avatars as route_module

        source = inspect.getsource(route_module.serve_asset_avatar)
        assert "Content-Security-Policy" in source
        assert "sandbox" in source
        assert "X-Content-Type-Options" in source


class TestAuthorizationFailsClosed:
    def test_an_asset_with_no_resolvable_project_is_treated_as_absent(self) -> None:
        # documents and files allow a NULL project_id. Returning None here and
        # letting the caller skip verification for those rows would hand every
        # authenticated user access to them.
        import uuid as _uuid
        from unittest.mock import patch

        from backend.api.assets import avatars as route_module

        with patch.object(route_module, "_owning_project", wraps=route_module._owning_project):
            with patch("backend.modules.assets.registry.resolve_asset_project", return_value=None):
                with pytest.raises(route_module.HTTPException) as caught:
                    route_module._owning_project(
                        object(),
                        "document",
                        _uuid.uuid4(),
                        named_project_id=None,
                        user=object(),
                    )
        assert caught.value.status_code == 404

    @pytest.mark.asyncio
    async def test_serve_route_uses_the_owning_project_tenant(self) -> None:
        from backend.api.assets import avatars as route_module
        from backend.core.middleware.tenant_context import get_tenant_id

        project_id = uuid.uuid4()
        project_tenant = uuid.uuid4()
        avatar = SimpleNamespace(
            content_type="image/png",
            object_key="avatar-key",
            updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            size_bytes=11,
        )

        @contextmanager
        def fake_session():
            yield object()

        def load_avatar(_key: str) -> bytes:
            assert get_tenant_id() == project_tenant
            return b"image-bytes"

        storage = SimpleNamespace(get=Mock(side_effect=load_avatar))
        with (
            patch.object(route_module, "get_session", fake_session),
            patch.object(route_module, "_owning_project", return_value=project_id),
            patch.object(route_module, "verify_asset_capability"),
            patch.object(route_module, "get_project_tenant_id", return_value=project_tenant),
            patch.object(route_module, "get_avatar", return_value=avatar) as get_avatar,
            patch.object(route_module, "get_object_storage", return_value=storage),
        ):
            response = await route_module.serve_asset_avatar(
                asset_kind=route_module.AssetKind.ENTITY,
                asset_id=ASSET,
                user=SimpleNamespace(tenant_id=None),
            )

        assert response.body == b"image-bytes"
        get_avatar.assert_called_once_with(
            ANY,
            tenant_id=project_tenant,
            asset_kind="entity",
            asset_id=ASSET,
        )

    @pytest.mark.asyncio
    async def test_bound_avatar_write_uses_the_owning_project_tenant(self) -> None:
        from backend.api.assets import avatars as route_module
        from backend.core.middleware.tenant_context import get_tenant_id

        avatar = SimpleNamespace(content_type="image/png", object_key="avatar-key")
        session = SimpleNamespace(commit=Mock(), refresh=Mock())

        @contextmanager
        def fake_session():
            yield session

        async def fetch_image(_url: str) -> tuple[bytes, str]:
            return b"image-bytes", "image/png"

        def store_avatar(*_args, **_kwargs):
            assert get_tenant_id() == TENANT
            return avatar

        with (
            patch.object(route_module, "fetch_public_url", side_effect=fetch_image),
            patch.object(route_module, "get_session", fake_session),
            patch.object(route_module, "set_avatar", side_effect=store_avatar),
        ):
            stored = await route_module._materialize_bound_avatar(
                tenant_id=TENANT,
                project_id=uuid.uuid4(),
                asset_kind="entity",
                asset_id=ASSET,
                image_url="https://example.com/avatar.png",
            )

        assert stored == ("image/png", "avatar-key")
        session.commit.assert_called_once_with()


class TestServeCaching:
    @pytest.mark.asyncio
    async def test_matching_etag_304s_without_touching_storage(self) -> None:
        from backend.api.assets import avatars as route_module

        avatar = SimpleNamespace(
            content_type="image/png",
            object_key="avatar-key",
            updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            size_bytes=11,
        )
        expected_etag = f'W/"{int(avatar.updated_at.timestamp())}-{avatar.size_bytes}"'

        @contextmanager
        def fake_session():
            yield object()

        storage = SimpleNamespace(get=Mock(return_value=b"image-bytes"))
        with (
            patch.object(route_module, "get_session", fake_session),
            patch.object(route_module, "_owning_project", return_value=uuid.uuid4()),
            patch.object(route_module, "verify_asset_capability"),
            patch.object(route_module, "get_project_tenant_id", return_value=uuid.uuid4()),
            patch.object(route_module, "get_avatar", return_value=avatar),
            patch.object(route_module, "get_object_storage", return_value=storage),
        ):
            response = await route_module.serve_asset_avatar(
                asset_kind=route_module.AssetKind.ENTITY,
                asset_id=ASSET,
                if_none_match=expected_etag,
                user=SimpleNamespace(tenant_id=None),
            )

        assert response.status_code == 304
        assert response.headers["ETag"] == expected_etag
        storage.get.assert_not_called()

    @pytest.mark.asyncio
    async def test_full_response_carries_etag_and_revalidation_caching(self) -> None:
        from backend.api.assets import avatars as route_module

        avatar = SimpleNamespace(
            content_type="image/png",
            object_key="avatar-key",
            updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            size_bytes=11,
        )

        @contextmanager
        def fake_session():
            yield object()

        storage = SimpleNamespace(get=Mock(return_value=b"image-bytes"))
        with (
            patch.object(route_module, "get_session", fake_session),
            patch.object(route_module, "_owning_project", return_value=uuid.uuid4()),
            patch.object(route_module, "verify_asset_capability"),
            patch.object(route_module, "get_project_tenant_id", return_value=uuid.uuid4()),
            patch.object(route_module, "get_avatar", return_value=avatar),
            patch.object(route_module, "get_object_storage", return_value=storage),
        ):
            response = await route_module.serve_asset_avatar(
                asset_kind=route_module.AssetKind.ENTITY,
                asset_id=ASSET,
                user=SimpleNamespace(tenant_id=None),
            )

        assert response.status_code == 200
        assert "ETag" in response.headers
        assert response.headers["Cache-Control"] == "private, max-age=3600"


class TestServeBoundUrlPathSurvivesRefactor:
    @pytest.mark.asyncio
    async def test_missing_avatar_with_no_binding_404s(self) -> None:
        from backend.api.assets import avatars as route_module

        @contextmanager
        def fake_session():
            yield object()

        with (
            patch.object(route_module, "get_session", fake_session),
            patch.object(route_module, "_owning_project", return_value=uuid.uuid4()),
            patch.object(route_module, "verify_asset_capability"),
            patch.object(route_module, "get_project_tenant_id", return_value=uuid.uuid4()),
            patch.object(route_module, "get_avatar", return_value=None),
            patch.object(route_module, "bound_image_urls", return_value={}),
        ):
            with pytest.raises(route_module.HTTPException) as caught:
                await route_module.serve_asset_avatar(
                    asset_kind=route_module.AssetKind.ENTITY,
                    asset_id=ASSET,
                    user=SimpleNamespace(tenant_id=None),
                )
        assert caught.value.status_code == 404
