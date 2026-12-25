"""App run endpoints, SDK shapes and canonical guidance stay one contract."""

import json
import re
from pathlib import Path

import pytest

from backend.api.managed_pipelines.app_run_schemas import AppPipelineRunRead, AppPipelineTriggerRead
from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[4]


def test_native_and_portable_pipeline_routes_share_the_reviewed_registry():
    source = (ROOT / "sdks/typescript/src/pipelines.ts").read_text()
    declaration = re.search(r"export const PIPELINE_ENDPOINTS = (\{.*?\}) as const;", source, re.S)
    assert declaration is not None
    endpoints = json.loads(declaration[1])
    assert set(endpoints) == {"list", "start", "runs", "status", "cancel"}
    manifest = json.loads((ROOT / "backend/api/public_api_manifest.json").read_text())
    documented = {method["name"] for method in app_sdk_reference()["methods"]}
    for row in endpoints.values():
        operation = next(
            op
            for op in manifest["operations"]
            if op["method"] == row["method"].lower() and op["path"] == "/api" + row["path"]
        )
        assert operation["app_sdk"] in documented
        assert operation["instructions"] == "pipelines"
    bridge = (ROOT / "frontend/src/modules/app-workspace/appApiProxyBridge.ts").read_text()
    assert "Object.entries(PIPELINE_ENDPOINTS)" in bridge
    assert "pipelineRoutePattern(" in bridge
    promotion = next(
        op for op in manifest["operations"] if op["path"].endswith("/files/{file_id}/promote")
    )
    assert promotion["app_sdk"] == "promoteFile"


@pytest.mark.parametrize(
    "name,model", [("PipelineRun", AppPipelineRunRead), ("PipelineTrigger", AppPipelineTriggerRead)]
)
def test_sdk_pipeline_response_fields_match_the_actual_api(name, model):
    source = (ROOT / "sdks/typescript/src/pipelines.ts").read_text()
    declaration = re.search(r"export interface " + name + r" \{(.*?)\n\}", source, re.S)
    assert declaration is not None
    fields = set(re.findall(r"^  (\w+):", declaration[1], re.M))
    assert fields == set(model.model_fields)
