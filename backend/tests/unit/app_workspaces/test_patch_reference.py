"""The patch formats have to reach the model, not just the parser.

The tool advertised ``action=apply_patch`` for a long time without ever
describing the format, so the model guessed a grammar, the guess failed to
parse, and it fell back to rewriting whole files.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from backend.core.agent.app_workspace.control_tool import ControlAppWorkspaceTool
from backend.core.agent.app_workspace.patch_reference import (
    APP_THEME_DEFAULT_GUIDANCE,
    PATCH_FORMATS,
    SOURCE_CONVENTIONS,
    app_patch_reference,
)
from backend.models.workspaces.app import AppWorkspaceUpdate
from backend.models.workspaces.app_contracts import (
    APPLY_PATCH_EXAMPLE,
    SOURCE_EDIT_HINT,
    UNIFIED_DIFF_EXAMPLE,
)
from backend.modules.app_workspaces.source_patch import apply_source_patch


def _control_tool() -> ControlAppWorkspaceTool:
    # schema() reads none of these; it is pure metadata.
    return ControlAppWorkspaceTool(
        session_factory=None,
        project_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        auth_user=None,  # type: ignore[arg-type]
    )


def test_control_tool_schema_carries_the_patch_grammar() -> None:
    description = _control_tool().schema()["description"]

    for marker in (
        "*** Begin Patch",
        "*** Add File: ",
        "*** Update File: ",
        "*** Delete File: ",
        "*** Move to: ",
        "*** End of File",
        "*** End Patch",
    ):
        assert marker in description, f"the model is never shown {marker!r}"


def test_schema_documents_the_conventions_that_were_being_violated() -> None:
    description = _control_tool().schema()["description"]

    assert "src/components/" in description
    assert "Never minify" in description
    assert "prefer a patch" in description.lower() or "apply_patch" in description
    assert "always start with EmbeddedNetworkPane" in description
    assert "listEntities/listRelationships" in description


def test_the_documented_example_patch_actually_applies() -> None:
    """A grammar the model follows literally must not fail the parser."""

    start = PATCH_FORMATS.index("*** Begin Patch\n*** Add File: src/components/Totals.tsx")
    end = PATCH_FORMATS.index("*** End Patch", start) + len("*** End Patch")
    documented_example = PATCH_FORMATS[start:end]

    result = apply_source_patch(
        {
            "src/main.tsx": "import App from './App';\n",
            "src/App.tsx": (
                "import { useState } from 'react';\n"
                "\n"
                "export default function App() {\n"
                "  return <main />;\n"
                "}\n"
            ),
            "src/unused.ts": "export const dead = true;\n",
        },
        documented_example,
    )

    assert "src/unused.ts" not in result.files
    assert result.files["src/components/Totals.tsx"] == (
        "export function Totals() {\n  return <section />;\n}\n"
    )
    assert "import { Totals } from './components/Totals';" in result.files["src/App.tsx"]


def test_control_tool_schema_leads_with_unified_diffs() -> None:
    description = _control_tool().schema()["description"]

    assert description.index("Unified diff (default)") < description.index(
        "apply_patch envelope (alternative)"
    )
    assert "--- /dev/null" in description
    patch_field = _control_tool().schema()["parameters"]["properties"]["patch"]["description"]
    assert "unified diff" in patch_field


def test_the_documented_unified_diff_example_actually_applies() -> None:
    assert UNIFIED_DIFF_EXAMPLE in PATCH_FORMATS
    app = "import { useState } from 'react';\nconst title = 'Old';\n"

    result = apply_source_patch(
        {"src/main.tsx": "import App from './App';\n", "src/App.tsx": app}, UNIFIED_DIFF_EXAMPLE
    )

    assert result.files["src/App.tsx"] == app.replace("Old", "New")


def test_every_patch_example_is_the_one_shared_constant() -> None:
    """The schema, the error hint, the in-app tool and both coding-agent docs
    show the same example, so none of them can drift into a format the parser
    rejects."""

    docs = Path(__file__).resolve().parents[4] / "docs" / "api"
    assert UNIFIED_DIFF_EXAMPLE in (docs / "coding-agents.md").read_text(encoding="utf-8")
    assert UNIFIED_DIFF_EXAMPLE in SOURCE_EDIT_HINT
    assert APPLY_PATCH_EXAMPLE in SOURCE_EDIT_HINT
    patch_field = AppWorkspaceUpdate.model_fields["patch"].description or ""
    assert UNIFIED_DIFF_EXAMPLE in patch_field and APPLY_PATCH_EXAMPLE in patch_field
    apply_source_patch(
        {"src/main.tsx": "x\n", "src/App.tsx": "const title = 'Old';\n"}, APPLY_PATCH_EXAMPLE
    )


def test_reference_bundles_grammar_and_conventions() -> None:
    reference = app_patch_reference()

    assert PATCH_FORMATS in reference
    assert "src/hooks/" in reference


def test_capability_guidance_reuses_the_same_conventions() -> None:
    """One source of truth: the capability guidance used to retype these
    rules by hand, so the two copies would drift on the next edit."""

    from backend.core.agent.app_workspace.patch_reference import SOURCE_CONVENTIONS
    from backend.core.agent.workspace_capabilities.definitions.app import (
        APP_WORKSPACE_CAPABILITY,
    )

    assert SOURCE_CONVENTIONS in APP_WORKSPACE_CAPABILITY.control_guidance


def test_conventions_state_which_origins_a_stylesheet_may_reach() -> None:
    """The compiler allows these two origins and no others. An agent that is
    not told so either avoids webfonts altogether or writes an import the build
    rejects, and neither outcome names the actual rule."""

    from backend.core.agent.app_workspace.patch_reference import SOURCE_CONVENTIONS

    assert "fonts.googleapis.com" in SOURCE_CONVENTIONS
    assert "fonts.gstatic.com" in SOURCE_CONVENTIONS
    assert "No other origin is allowed at runtime." in SOURCE_CONVENTIONS


def test_conventions_pin_tailwind_theme_and_governed_action_feedback() -> None:
    from backend.core.agent.app_workspace.patch_reference import SOURCE_CONVENTIONS

    assert "Tailwind CSS is built in" in SOURCE_CONVENTIONS
    assert "bg-background" in SOURCE_CONVENTIONS
    assert "getEntityLifecycle" in SOURCE_CONVENTIONS
    assert "listEntities are not the operational lifecycle state" in SOURCE_CONVENTIONS
    assert "searchEntities queries indexed names and aliases" in SOURCE_CONVENTIONS
    assert "listEntityRelationships pages the selected entity's links" in SOURCE_CONVENTIONS
    assert "getEntityTimeSeriesSnapshot resolves every visible" in SOURCE_CONVENTIONS
    assert "listOperationalObjects" in SOURCE_CONVENTIONS
    assert "getEntityOperations, or getEntityAvatar call per row" in SOURCE_CONVENTIONS
    assert "native Lodge workbench surface" in SOURCE_CONVENTIONS
    assert "Prefer Lodge semantic tokens over declaring `:root` theme tokens" in SOURCE_CONVENTIONS
    assert "A custom layout is normal; a custom" in SOURCE_CONVENTIONS


def test_tenant_theme_default_is_front_loaded_and_explicit() -> None:
    assert f"VISUAL DEFAULT: {APP_THEME_DEFAULT_GUIDANCE}" in SOURCE_CONVENTIONS
    for phrase in (
        "active Semantic Lodge tenant theme",
        "visual baseline, not a rigid constraint",
        "prefer semantic tokens or utilities",
        "deliberate custom direction",
    ):
        assert phrase in APP_THEME_DEFAULT_GUIDANCE


def test_conventions_require_functional_custom_app_content() -> None:
    for phrase in (
        "strictly functional work surfaces, never marketing pages",
        "marketing copy, slogans, taglines",
        "Limit visible text to labels needed",
        "Never use fake icons: no emoji, Unicode glyphs",
        "Every control must work as labeled",
        "decorative cards or panels",
    ):
        assert phrase in SOURCE_CONVENTIONS
