"""Every executable native App SDK export must have an agent-facing contract."""

from __future__ import annotations

import json
import re

import pytest

from backend.api.mcp.guidance import (
    REPO_ROOT,
    app_sdk_instructions,
    default_instructions,
    topic_instructions,
)
from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference

pytestmark = pytest.mark.contract


def exported_names(source: str) -> set[str]:
    names = set(
        re.findall(r"export (?:const|let|var|(?:async )?function|class)\s+([A-Za-z]\w*)", source)
    )
    groups = re.findall(r"export (?:const|let|var)\s*\{([^}]+)\}\s*=", source)
    groups += re.findall(r"export\s*\{([^}]+)\}\s*from", source)
    declarations = len(names) + len(groups)
    assert declarations == len(re.findall(r"\bexport\s", source)), (
        "Unsupported SDK export syntax; update the reference checker instead of skipping it"
    )
    for group in groups:
        assert all(
            re.fullmatch(r"\s*[A-Za-z]\w*\s*", name) for name in group.split(",") if name.strip()
        ), "Unsupported SDK binding; update the reference checker"
        names.update(name.strip() for name in group.split(",") if name.strip())
    return names


def native_exports() -> set[str]:
    source = (REPO_ROOT / "frontend/src/modules/app-workspace/appSdkModule.ts").read_text()
    return exported_names(source.split("String.raw`", 1)[1].rsplit("`;", 1)[0])


def test_every_native_sdk_export_is_documented_and_no_method_is_invented() -> None:
    exports = native_exports()
    methods = [method["name"] for method in app_sdk_reference()["methods"]]
    assert len(exports) >= 74, "SDK export extraction stopped seeing the executable surface"
    assert len(methods) == len(set(methods)), "Duplicate SDK reference entries"
    assert set(methods) == exports, {
        "undocumented": sorted(exports - set(methods)),
        "unexported": sorted(set(methods) - exports),
    }


def test_new_exports_cannot_disappear_from_the_reference_check() -> None:
    source = "export const newCapability = () => {}; export const { uploadFile } = assets;"
    assert exported_names(source) == {"newCapability", "uploadFile"}
    methods = {method["name"] for method in app_sdk_reference()["methods"]}
    assert exported_names(source) - methods == {"newCapability"}


def test_alternate_export_syntax_is_checked_or_rejected() -> None:
    assert exported_names("export async function newCapability() {}") == {"newCapability"}
    with pytest.raises(AssertionError, match="Unsupported SDK export syntax"):
        exported_names('export * from "@lodge/sdk/new-module";')
    with pytest.raises(AssertionError, match="Unsupported SDK binding"):
        exported_names('export { method as newCapability } from "module";')


def test_mcp_serves_the_full_internal_reference_without_a_new_tool_argument() -> None:
    text = app_sdk_instructions()
    payload = text.split("```json\n", 1)[1].rsplit("\n```", 1)[0]
    assert json.loads(payload) == app_sdk_reference()
    assert text in default_instructions()
    assert text in topic_instructions("apps")


def test_uploads_and_actual_transport_limits_are_explicit() -> None:
    reference = app_sdk_reference()
    methods = {method["name"]: method for method in reference["methods"]}
    assert methods["uploadFile"]["signature"] == (
        "uploadFile(file: Blob|File, { filename?, folderId?, signal?, "
        "resumeSessionId?, onSession?, onProgress? })"
    )
    assert (
        methods["uploadDocument"]["signature"] == "uploadDocument(file: Blob|File, { filename? })"
    )
    assert "50 GB" in methods["uploadFile"]["note"]
    assert "verifies every stored part" in methods["uploadFile"]["note"]
    assert {"getUploadLimits", "getFileUpload", "cancelFileUpload"} <= methods.keys()
    assert "no host payload files" in methods["uploadFile"]["note"]
    assert {
        "promoteFile",
        "listPipelineTriggers",
        "startPipelineRun",
        "getPipelineRun",
        "cancelPipelineRun",
    } <= methods.keys()
    assert "allow_app_runs=true" in methods["listPipelineTriggers"]["note"]
    assert "pipeline.run" in methods["startPipelineRun"]["note"]
