from __future__ import annotations

import uuid
from io import BytesIO

import pytest
from lodge_egress import EgressError
from sqlalchemy.dialects import postgresql

import backend.core.agent.asset_avatar_tool as avatar_tool
from backend.core.agent.asset_avatar_tool import (
    InspectWebImageTool,
    ListAssetAvatarsTool,
    SetAssetAvatarTool,
)
from backend.core.agent.contracts import AgentInvocationContext
from backend.models.assets.avatars import AssetAvatar

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


def _png_bytes(size: tuple[int, int] = (24, 12)) -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", size, (20, 80, 140)).save(buffer, format="PNG")
    return buffer.getvalue()


async def test_inspect_web_image_surfaces_pixels_to_vision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image_url = "https://images.example.com/person.png"

    async def fetch(url: str) -> tuple[bytes, str]:
        assert url == image_url
        return _png_bytes(), "image/png"

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)

    tool = InspectWebImageTool()
    result = await tool.execute({"image_url": image_url})

    assert tool.is_read_only() is True
    assert result["ok"] is True
    assert result["image_url"] == image_url
    assert result["content_type"] == "image/png"
    assert result["pixel_size"] == [24, 12]
    assert result["_vision_images"][0].startswith("data:image/png;base64,")
    assert "identity verification" in result["_vision_caption"]
    assert "untrusted content" in result["_vision_caption"]
    assert "path" not in result


async def test_inspect_web_image_refuses_unsafe_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(url: str) -> tuple[bytes, str]:
        raise EgressError("private target")

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)

    result = await InspectWebImageTool().execute(
        {"image_url": "http://169.254.169.254/latest/meta-data"}
    )

    assert result == {
        "ok": False,
        "error": "That image could not be inspected: private target",
    }


async def test_inspect_web_image_rejects_non_image_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(url: str) -> tuple[bytes, str]:
        return b"<html>not an image</html>", "text/html"

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)

    result = await InspectWebImageTool().execute({"image_url": "https://example.com/profile"})

    assert result["ok"] is False
    assert "Unsupported image type" in result["error"]


async def test_inspect_web_image_requires_raster_alternative_for_svg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(url: str) -> tuple[bytes, str]:
        return b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "image/svg+xml"

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)

    result = await InspectWebImageTool().execute({"image_url": "https://example.com/logo.svg"})

    assert result["ok"] is False
    assert "Find a PNG, JPEG, WebP, or GIF version" in result["error"]


async def test_inspect_web_image_reports_malformed_pixels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(url: str) -> tuple[bytes, str]:
        return b"not really a png", "image/png"

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)

    result = await InspectWebImageTool().execute({"image_url": "https://example.com/broken.png"})

    assert result["ok"] is False
    assert "could not open" in result["error"]


async def test_inspect_web_image_requires_url() -> None:
    result = await InspectWebImageTool().execute({})

    assert result == {"ok": False, "error": "image_url is required."}


async def test_set_asset_avatar_emits_action_and_citation_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    user_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    evidence_id = uuid.uuid4()
    image_url = "https://images.example.com/logo.png"
    calls: dict[str, object] = {}

    async def fetch(url: str) -> tuple[bytes, str]:
        assert url == image_url
        return _png_bytes(), "image/png"

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def commit(self) -> None:
            calls["committed"] = True

    def record_action(_session, **kwargs) -> bool:
        calls["action"] = kwargs
        return True

    def record_citations(_session, **kwargs) -> int:
        calls["citations"] = kwargs
        return 1

    monkeypatch.setattr(avatar_tool, "fetch_public_url", fetch)
    monkeypatch.setattr(
        avatar_tool,
        "set_avatar",
        lambda *_args, **kwargs: calls.update(set_avatar=kwargs),
    )
    monkeypatch.setattr(avatar_tool, "record_agent_action", record_action)
    monkeypatch.setattr(avatar_tool, "record_asset_ref_citations", record_citations)
    monkeypatch.setattr(
        "backend.modules.assets.registry.resolve_asset_project",
        lambda _session, kind, asset_id: project_id,
    )

    tool = SetAssetAvatarTool(
        lambda: FakeSession(),
        project_id,
        user_id,
        tenant_id=tenant_id,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=uuid.uuid4(),
            model_id="gpt-5.6-sol",
            tool_name="set_asset_avatar",
            tool_call_id="call-1",
            turn_index=1,
            user_id=user_id,
        )
    )
    asset_refs = [{"kind": "entity", "id": str(evidence_id)}]
    result = await tool.execute(
        {
            "kind": "entity",
            "asset_id": str(entity_id),
            "image_url": image_url,
            "asset_refs": asset_refs,
        }
    )

    assert "asset_refs" in tool.schema()["parameters"]["properties"]
    assert result["ok"] is True
    assert result["_provenance"] == {"emitted": True, "records": 2}
    assert calls["committed"] is True
    assert calls["action"]["target_id"] == entity_id
    assert calls["action"]["tenant_id"] == tenant_id
    assert calls["action"]["extra"] == {"source_url": image_url}
    assert calls["set_avatar"]["tenant_id"] == tenant_id
    assert calls["citations"]["raw_asset_refs"] == asset_refs


async def test_list_asset_avatars_prefers_branch_assignment_and_paginates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    first_id = uuid.uuid4()
    second_id = uuid.uuid4()
    calls: dict[str, object] = {}

    def avatar(asset_id: uuid.UUID, *, branch: uuid.UUID | None, source: str) -> AssetAvatar:
        return AssetAvatar(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch,
            asset_kind="entity",
            asset_id=asset_id,
            object_key=f"avatars/{asset_id}",
            content_type="image/png",
            size_bytes=12,
            source=source,
            source_ref=f"https://images.example.com/{asset_id}.png",
        )

    rows = [
        avatar(first_id, branch=None, source="upload"),
        avatar(first_id, branch=branch_id, source="agent"),
        avatar(second_id, branch=branch_id, source="agent"),
    ]

    class FakeResult:
        def all(self):
            return rows

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def exec(self, statement):
            calls["statement"] = statement
            return FakeResult()

    monkeypatch.setattr(avatar_tool, "current_project_branch_id", lambda: branch_id)
    # No merges: every stored id presents as itself.
    monkeypatch.setattr(avatar_tool, "foldable_members_of", lambda _session, **_kw: {})
    monkeypatch.setattr(
        avatar_tool,
        "fold_targets",
        lambda _session, *, project_id, entity_ids: {
            entity_id: entity_id for entity_id in entity_ids
        },
    )
    tool = ListAssetAvatarsTool(
        lambda: FakeSession(),
        project_id,
        tenant_id=tenant_id,
    )

    first_page = await tool.execute({"limit": 1})
    second_page = await tool.execute({"limit": 1, "offset": 1})
    targeted = await tool.execute({"asset_ids": [str(first_id)]})

    assert tool.is_read_only() is True
    assert "asset_ids" in tool.schema()["parameters"]["properties"]
    assert first_page["total"] == 2
    assert first_page["has_more"] is True
    assert first_page["next_offset"] == 1
    assert second_page["has_more"] is False
    assert await tool.execute({"limit": "many"}) == {"error": "limit and offset must be integers."}
    returned = first_page["avatars"] + second_page["avatars"]
    assert {row["asset_id"] for row in returned} == {str(first_id), str(second_id)}
    first = next(row for row in returned if row["asset_id"] == str(first_id))
    assert first["source"] == "agent"
    assert targeted["total"] == 1
    assert targeted["avatars"][0]["asset_id"] == str(first_id)
    assert tenant_id in calls["statement"].compile().params.values()
    # Main's avatars must reach a branch: IN (NULL, ...) never matches NULL.
    where = str(calls["statement"].whereclause.compile(dialect=postgresql.dialect()))
    assert "asset_avatars.project_branch_id IS NULL OR" in where
    assert await tool.execute({"asset_ids": ["not-a-uuid"]}) == {
        "error": "asset_ids must contain only UUIDs."
    }
