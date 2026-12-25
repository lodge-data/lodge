from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[4]


def _frontend_source(relative_path: str) -> str:
    return (ROOT / "frontend/src" / relative_path).read_text()


def test_models_route_renders_the_project_wide_studio() -> None:
    source = _frontend_source("pages/ProjectModelsPage.tsx")
    assert "<Navigate" in source
    assert "modelWorkspaceUrl(projectId" in source
    assert 'const selectedModelId = searchParams.get("model")' in source
    assert "modelId: selectedModelId" in source
    assert 'creating: searchParams.get("new") === "1"' in source


def test_model_creation_opens_inside_the_project_studio() -> None:
    actions = _frontend_source("modules/workspace/projectWorkspaceCreateActions.ts")
    dispatcher = _frontend_source("modules/workspace/useProjectWorkspaceCreateAction.ts")
    studio = _frontend_source("modules/models/ModelStudio.tsx")
    creation = _frontend_source("modules/models/ModelCreationWorkbench.tsx")

    assert 'mode: "open-model-studio"' in actions
    assert "navigate(modelWorkspaceUrl(projectId, { creating: true, folderId }))" in dispatcher
    assert "<ModelCreationWorkbench" in studio
    assert 'data-testid="model-creation-workbench"' in creation
    assert "<Dialog" not in creation


def test_model_detail_route_is_an_asset_info_page() -> None:
    route_source = _frontend_source("pages/ModelDetailPage.tsx")
    info_source = _frontend_source("pages/ModelAssetInfoPage.tsx")

    assert "ModelAssetInfoPage" in route_source
    assert "ModelWorkspace" not in route_source
    assert "<AssetInfoLayout" in info_source
    assert "modelWorkspaceUrl(projectId ?? model.project_id" in info_source
    assert "modelId: model.id" in info_source


def test_model_assets_do_not_create_chat_workspaces() -> None:
    source = _frontend_source("modules/workspace/assetKindMeta.ts")
    model_entry = source.split("  model: {", maxsplit=1)[1].split("\n  },", maxsplit=1)[0]

    assert "chatKind: null" in model_entry
    assert "locationPath:" not in model_entry
