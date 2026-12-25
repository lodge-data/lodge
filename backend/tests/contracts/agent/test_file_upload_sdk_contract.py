"""The upload API, both SDK transports and canonical instructions cannot drift."""

import json
import re
from pathlib import Path

import pytest

from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[4]


def test_upload_progress_schema_matches_the_shared_sdk():
    from backend.api.files.schemas import UploadSessionRead

    source = (ROOT / "sdks/typescript/src/file_uploads.ts").read_text()
    declaration = re.search(r"export interface FileUploadSession \{(.*?)\n\}", source, re.S)
    assert declaration is not None
    fields = set(re.findall(r"^\s*(\w+):", declaration[1], re.M))
    assert fields == set(UploadSessionRead.model_fields)


def test_every_upload_route_is_shared_documented_or_explicitly_excluded():
    source = (ROOT / "sdks/typescript/src/file_uploads.ts").read_text()
    declaration = re.search(
        r"export const FILE_UPLOAD_ENDPOINTS = (\{.*?\}) as const;", source, re.S
    )
    assert declaration is not None, "Update the checker when the route declaration syntax changes"
    endpoints = json.loads(declaration[1])
    assert set(endpoints) == {
        "limits",
        "create",
        "list",
        "status",
        "checksums",
        "finalize",
        "chunk",
        "cancel",
    }
    expected = {(row["method"].lower(), "/api" + row["path"]) for row in endpoints.values()}
    manifest = json.loads((ROOT / "backend/api/public_api_manifest.json").read_text())
    actual = set()
    documented = {row["name"] for row in app_sdk_reference()["methods"]}
    for operation in manifest["operations"]:
        if not re.fullmatch(
            r"/api/projects/\{project_id\}/files/upload(?:/.*)?", operation["path"]
        ):
            continue
        key = (operation["method"], operation["path"])
        if operation.get("app_sdk"):
            assert operation["app_sdk"] in documented
            assert not operation.get("app_sdk_exclusion"), "A route cannot be included and excluded"
            actual.add(key)
        else:
            assert operation.get("app_sdk_exclusion", "").strip(), (
                f"{key}: record the App SDK method or an explicit exclusion reason"
            )
        assert operation["instructions"] in manifest["instruction_topics"]
    assert actual == expected, {"missing": expected - actual, "unshared": actual - expected}
    bridge = (ROOT / "frontend/src/modules/app-workspace/appApiProxyBridge.ts").read_text()
    binary = (ROOT / "frontend/src/modules/app-workspace/appApiBinaryBridge.ts").read_text()
    assert "Object.entries(FILE_UPLOAD_ENDPOINTS)" in bridge
    assert re.search(
        r'fileUploadRoutePattern\(\s*"chunk",\s*CURRENT_PROJECT,\s*UUID,?\s*\)', binary
    )
