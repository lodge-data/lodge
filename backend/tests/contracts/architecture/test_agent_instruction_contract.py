"""External method exposure, deliberate omissions and guidance must agree."""

from __future__ import annotations

import copy
import inspect
import json
import runpy
from pathlib import Path

import pytest

from backend.api.mcp.guidance import (
    REPO_ROOT,
    default_instructions,
    document_section,
    source_digest,
    topic_instructions,
)
from backend.api.public_contract import instruction_topics, public_exclusions, public_operations

pytestmark = pytest.mark.contract
check_manifest = runpy.run_path(str(REPO_ROOT / "scripts/check-agent-instructions.py"))[
    "check_manifest"
]


@pytest.mark.skipif(
    not (REPO_ROOT / ".github/workflows/production-release.yml").exists(),
    reason="reviewed sources include private release files the public tree omits",
)
def test_every_public_method_and_exclusion_has_current_reviewed_instructions() -> None:
    manifest = json.loads((REPO_ROOT / "backend/api/public_api_manifest.json").read_text())
    assert check_manifest(manifest) == []


def test_each_operation_handler_is_inside_its_instruction_review_sources() -> None:
    from fastapi.routing import APIRoute

    from backend.main import app

    sources = {
        (method.lower(), route.path): Path(inspect.getsourcefile(inspect.unwrap(route.endpoint)))
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    topics = instruction_topics()
    for operation in (*public_operations(), *public_exclusions()):
        key = (operation["method"], operation["path"])
        topic = topics[operation["instructions"]]
        paths = {path for pattern in topic["source_globs"] for path in REPO_ROOT.glob(pattern)}
        assert sources[key] in paths, f"{key}: handler escaped instruction source review"


def test_generated_mcp_methods_point_to_their_canonical_instructions() -> None:
    from backend.api.mcp.protocol import tool_catalog
    from backend.main import app

    catalog = tool_catalog(app)
    for tool in catalog.values():
        operation = next(
            op
            for op in public_operations()
            if op["method"] == tool.method.lower() and op["path"] == tool.path
        )
        assert f"topic={operation['instructions']!r}" in tool.definition["description"]


def test_runtime_image_bundles_every_referenced_canonical_document(tmp_path: Path) -> None:
    import shlex
    import shutil

    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    # Collect stage definitions so we follow FROM <parent> AS <stage> inheritance
    # (the backend stage inherits shared runtime COPY instructions from backend-base).
    stage_parent: dict[str, str] = {}
    stage_copies: dict[str, list[str]] = {}
    current_stage: str | None = None
    for line in dockerfile.splitlines():
        if line.startswith("FROM "):
            parts = line.split()
            current_stage = parts[-1] if len(parts) >= 4 and parts[-2] == "AS" else None
            if current_stage is not None:
                stage_parent[current_stage] = parts[1]
                stage_copies.setdefault(current_stage, [])
        elif current_stage is not None and line.startswith("COPY ") and "--from=" not in line:
            stage_copies[current_stage].append(line)

    inherited_stages: list[str] = []
    cursor: str | None = "backend"
    while cursor is not None and cursor in stage_copies and cursor not in inherited_stages:
        inherited_stages.append(cursor)
        cursor = stage_parent.get(cursor)

    copied = set()
    for stage in reversed(inherited_stages):
        for line in stage_copies[stage]:
            tokens = [token for token in shlex.split(line)[1:] if not token.startswith("--")]
            destination = tokens[-1].removeprefix("./")
            for source in tokens[:-1]:
                if not source.startswith("docs/"):
                    continue
                target = (
                    destination + Path(source).name if destination.endswith("/") else destination
                )
                assert target == source, (
                    f"Instruction document copied to wrong runtime path: {line}"
                )
                staged = tmp_path / target
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / source, staged)
                copied.add(target)
    for topic in instruction_topics().values():
        assert topic["document"] in copied, f"API image omits {topic['document']}"
        assert document_section(topic, tmp_path) == document_section(topic)

    # This context uses a deny-all allowlist. A valid COPY cannot override it.
    rules = (REPO_ROOT / "Dockerfile.dockerignore").read_text().splitlines()
    assert "**" in rules
    release_workflow = REPO_ROOT / ".github/workflows/production-release.yml"
    inputs: list[str] = []
    if release_workflow.is_file():
        workflow = release_workflow.read_text()
        inputs = next(line for line in workflow.splitlines() if "lodge-backend|" in line)
        inputs = inputs.split("|")[-1].split()
    for topic in instruction_topics().values():
        document = topic["document"]
        assert f"!{document}" in rules, f"Docker build context excludes {document}"
        if inputs:
            assert any(document == path or document.startswith(path) for path in inputs), (
                f"Documentation edit will not rebuild the backend: {document}"
            )


def test_product_capabilities_are_visible_even_when_the_controls_are_excluded() -> None:
    text = default_instructions()
    for name, topic in instruction_topics().items():
        if topic["default"]:
            assert document_section(topic) in text
        instructions = topic_instructions(name)
        for operation in public_exclusions():
            if operation["instructions"] == name:
                assert operation["path"] in instructions
                assert operation["reason"] in instructions
    assert "My files" in text
    assert "not a\nbranch" in text
    assert "writer authority" in text


def test_publication_guidance_names_exactly_the_runtime_access_modes() -> None:
    import re

    from backend.modules.public_apps.access import ACCESS_MODES

    text = document_section(instruction_topics()["apps"])
    assert set(re.findall(r"^- `([^`]+)`:", text, re.M)) == set(ACCESS_MODES)


def test_saved_video_guidance_is_in_the_topics_actually_served_to_agents() -> None:
    apps = topic_instructions("apps")
    sources = topic_instructions("sources")
    assert "ownedInFolder" in apps and "last video ID" in apps
    assert "owned_in_folder" in sources and "last video ID" in sources


def test_personal_upload_guidance_is_served_with_library_instructions() -> None:
    library = topic_instructions("library")
    assert "asset.upload" in library and "Upload files" in library
    assert "without `asset.write.content`" in library


def test_sdk_workflow_runs_when_any_reviewed_source_or_guidance_document_changes() -> None:
    import fnmatch

    import yaml

    workflow_path = REPO_ROOT / ".github/workflows/public-sdks-lint.yml"
    if not workflow_path.is_file():
        pytest.skip("public-sdks-lint.yml is private-repo only")
    workflow = yaml.safe_load(workflow_path.read_text())
    triggers = workflow.get("on", workflow.get(True))
    paths = set()
    for topic in instruction_topics().values():
        paths.add(topic["document"])
        paths.update(
            path.relative_to(REPO_ROOT).as_posix()
            for pattern in topic["source_globs"]
            for path in REPO_ROOT.glob(pattern)
            if path.is_file()
        )
    for event in ("push", "pull_request"):
        patterns = triggers[event]["paths"]
        missed = sorted(
            path for path in paths if not any(fnmatch.fnmatchcase(path, p) for p in patterns)
        )
        assert not missed, f"{event} skips instruction sources: {missed}"


@pytest.fixture
def reviewed_manifest(tmp_path: Path) -> tuple[dict, Path]:
    (tmp_path / "source.py").write_text("value = 1\n")
    (tmp_path / "guide.md").write_text("# Guide\n\n## Actions\n\nRead before acting.\n")
    topic = {
        "document": "guide.md",
        "heading": "## Actions",
        "source_globs": ["*.py"],
        "review": {"reason": "The documented action matches its handler."},
    }
    topic["review"]["sha256"] = source_digest(topic, tmp_path)
    return {
        "operations": [{"method": "get", "path": "/api/items", "instructions": "actions"}],
        "excluded_operations": [
            {
                "method": "post",
                "path": "/api/items",
                "instructions": "actions",
                "reason": "Human-only action.",
            }
        ],
        "instruction_topics": {"actions": topic},
    }, tmp_path


@pytest.mark.parametrize("collection", ["operations", "excluded_operations"])
def test_new_method_or_opt_out_cannot_omit_instructions(reviewed_manifest, collection) -> None:
    manifest, root = reviewed_manifest
    assert check_manifest(manifest, root) == []
    del manifest[collection][0]["instructions"]
    assert any("missing or unknown instruction topic" in p for p in check_manifest(manifest, root))


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_source_changes_require_a_new_instruction_review(reviewed_manifest, change) -> None:
    manifest, root = reviewed_manifest
    # Keep another source so deleting a file tests the digest, not an empty glob.
    (root / "other.py").write_text("other = 1\n")
    topic = manifest["instruction_topics"]["actions"]
    topic["review"]["sha256"] = source_digest(topic, root)
    if change == "edit":
        (root / "source.py").write_text("value = 2\n")
    elif change == "add":
        (root / "added.py").write_text("added = True\n")
    else:
        (root / "source.py").unlink()
    assert any("sources changed" in p for p in check_manifest(manifest, root))


def test_review_cannot_lose_its_reason_or_reference_an_empty_section(reviewed_manifest) -> None:
    manifest, root = reviewed_manifest
    topic = manifest["instruction_topics"]["actions"]
    topic["review"]["reason"] = " "
    assert any("concrete reason" in p for p in check_manifest(manifest, root))
    (root / "guide.md").write_text("## Actions\n\n## Other\nText\n")
    assert any("Empty guidance" in p for p in check_manifest(manifest, root))


def test_deleted_heading_or_source_is_an_error(reviewed_manifest) -> None:
    manifest, root = reviewed_manifest
    changed = copy.deepcopy(manifest)
    changed["instruction_topics"]["actions"]["heading"] = "## Missing"
    assert any("Expected one" in p for p in check_manifest(changed, root))
    (root / "source.py").unlink()
    assert any("no files" in p for p in check_manifest(manifest, root))


def test_excluded_method_still_needs_its_opt_out_reason(reviewed_manifest) -> None:
    manifest, root = reviewed_manifest
    manifest["excluded_operations"][0]["reason"] = " "
    assert any("exclusion needs a concrete reason" in p for p in check_manifest(manifest, root))


@pytest.mark.parametrize(
    "arguments", [["--record", "access"], ["--record", "unknown", "--reason", "reviewed"]]
)
def test_recording_requires_a_reason_and_a_known_topic(arguments) -> None:
    import subprocess
    import sys

    manifest = REPO_ROOT / "backend/api/public_api_manifest.json"
    before = manifest.read_bytes()
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts/check-agent-instructions.py"), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert manifest.read_bytes() == before


def test_code_fences_do_not_cut_off_a_document_section(tmp_path: Path) -> None:
    text = "## Actions\n\n```python\n## This is code\n```\n\nComplete guidance.\n"
    (tmp_path / "guide.md").write_text(text + "\n## Next\nNot included.\n")
    assert (
        document_section({"document": "guide.md", "heading": "## Actions"}, tmp_path)
        == text.strip()
    )
