from __future__ import annotations

from types import SimpleNamespace

from backend.core.agent.app_workspace.write_summary import summarize_workspace_write


def test_write_summary_names_theme_findings_inline() -> None:
    workspace = SimpleNamespace(
        name="Prospects", id="workspace-1", project_id="project-1", revision=8
    )

    summary = summarize_workspace_write(
        "patch_sources",
        workspace,
        {"file_count": 0, "added": 0, "removed": 0, "files": []},
        {
            "finding_count": 2,
            "findings": [
                {"kind": "fixed_palette_color", "path": "src/styles.css"},
                {"kind": "custom_font_family", "path": "src/styles.css"},
            ],
        },
    )

    assert "Revision is now 8" in summary
    assert "/projects/project-1/apps/workspace-1/run" in summary
    assert "2 source finding(s) must be resolved before completion" in summary
    assert "fixed_palette_color in src/styles.css" in summary
    assert "custom_font_family in src/styles.css" in summary


def test_write_summary_says_when_an_edit_changed_nothing() -> None:
    workspace = SimpleNamespace(
        name="Prospects", id="workspace-1", project_id="project-1", revision=8
    )
    no_diff = {"file_count": 0, "added": 0, "removed": 0, "files": []}

    summary = summarize_workspace_write("apply_patch", workspace, no_diff, None, unchanged=True)

    assert "changed nothing" in summary
    assert "Revision stays 8" in summary
    assert "applied" not in summary
