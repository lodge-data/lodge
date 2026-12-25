"""The pptx deliverable skill: discovery, the default-approved sandbox import
root, and the lodge_skills.pptx helper building an openable, themed deck."""

from __future__ import annotations

import importlib.util
import io
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


def _load_helper():
    """Load the staged helper module straight from the skill package."""
    import backend.core.agent.skills as skills_pkg

    path = (
        Path(skills_pkg.__file__).parent
        / "packages"
        / "pptx"
        / "scripts"
        / "__init__.py"
    )
    spec = importlib.util.spec_from_file_location("lodge_skills_pptx_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pptx_skill_is_discovered() -> None:
    from backend.core.agent.skills import get_skill, skill_names

    skill = get_skill("pptx")
    assert skill is not None
    assert "pptx" in skill_names()
    assert skill.scripts_module == "lodge_skills.pptx"
    assert "pptx" in skill.deliverable_kinds
    assert "deck" in skill.deliverable_kinds
    assert "tasks/create_edit.md" in skill.docs
    assert "tasks/verify_render.md" in skill.docs


def test_pptx_skill_router_and_docs_readable() -> None:
    from backend.core.agent.skills import get_skill, read_skill_doc, read_skill_md

    skill = get_skill("pptx")
    assert "render" in read_skill_md(skill).lower()
    for doc in skill.docs:
        assert read_skill_doc(skill, doc)


def test_python_pptx_is_default_approved_for_sandbox() -> None:
    from backend.core.agent.workflow_automation.function_source_policy import (
        import_roots_for_package,
        is_default_approved_package,
    )

    assert is_default_approved_package("python-pptx") is True
    assert import_roots_for_package("python-pptx") == ("pptx",)


def test_pptx_import_root_allowed_in_run_python() -> None:
    from backend.core.agent.run_python.session_executor import ALLOWED_IMPORT_ROOTS

    assert "pptx" in ALLOWED_IMPORT_ROOTS


def test_helper_builds_openable_themed_deck(tmp_path) -> None:
    from PIL import Image

    helper = _load_helper()
    image_path = tmp_path / "fig.png"
    Image.new("RGB", (640, 360), (46, 116, 181)).save(image_path)

    prs = helper.new_presentation("Title", "Subtitle")
    helper.add_section_slide(prs, "Section")
    helper.add_bullets_slide(prs, "Points", ["One", ("Nested", 1), "Two"])
    helper.add_two_content_slide(
        prs, "Compare", ["a"], ["b"], left_heading="L", right_heading="R"
    )
    helper.add_table_slide(prs, "Data", ["A", "B"], [["1", "2"], ["3", "4"]])
    helper.add_chart_slide(prs, "Chart", ["x", "y"], {"s": [1, 2]}, chart_type="column")
    slide = helper.add_image_slide(prs, "Figure", str(image_path), caption="cap")
    helper.add_speaker_notes(slide, "notes")
    helper.add_closing_slide(prs, "Thanks")
    helper.set_footer(prs, "footer")
    helper.normalize_fonts(prs)

    buffer = io.BytesIO()
    prs.save(buffer)
    data = buffer.getvalue()
    assert data[:2] == b"PK"  # valid OOXML (zip) package

    from pptx import Presentation

    audit = helper.audit_deck(Presentation(io.BytesIO(data)))
    assert audit["slide_count"] == 8
    assert audit["empty_slides"] == 0
    assert audit["tables"] == 1
    assert audit["charts"] == 1
    assert audit["images"] == 1
