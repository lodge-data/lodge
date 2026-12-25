from __future__ import annotations

import pytest

from backend.modules.app_workspaces.source_patch import (
    SourcePatchError,
    apply_source_patch,
)

BASE = {
    "src/main.tsx": "import App from './App';\n",
    "src/App.tsx": "export default function App() {\n  return <main>Old</main>;\n}\n",
    "src/old.ts": "export const old = true;\n",
}


def test_applies_add_update_move_and_delete_atomically() -> None:
    result = apply_source_patch(
        BASE,
        """*** Begin Patch
*** Add File: src/new.ts
+export const value = 1;
*** Update File: src/App.tsx
@@ function App
-  return <main>Old</main>;
+  return <main>New</main>;
*** Update File: src/old.ts
*** Move to: src/moved.ts
@@
-export const old = true;
+export const moved = true;
*** End Patch""",
    )

    assert result.files["src/App.tsx"] == (
        "export default function App() {\n  return <main>New</main>;\n}\n"
    )
    assert result.files["src/new.ts"] == "export const value = 1;\n"
    assert result.files["src/moved.ts"] == "export const moved = true;\n"
    assert "src/old.ts" not in result.files
    assert result.changed_paths == (
        "src/new.ts",
        "src/App.tsx",
        "src/old.ts",
        "src/moved.ts",
    )


def test_rejects_traversal_and_required_entry_removal() -> None:
    with pytest.raises(SourcePatchError, match="normalized and relative"):
        apply_source_patch(
            BASE,
            "*** Begin Patch\n*** Add File: ../escape.ts\n+bad\n*** End Patch",
        )
    with pytest.raises(SourcePatchError, match="required entry"):
        apply_source_patch(
            BASE,
            "*** Begin Patch\n*** Delete File: src/main.tsx\n*** End Patch",
        )


def test_repeated_block_without_a_hint_is_refused_as_ambiguous() -> None:
    files = {**BASE, "src/repeated.ts": "same\nsame\n"}
    with pytest.raises(SourcePatchError, match="ambiguous"):
        apply_source_patch(
            files,
            "*** Begin Patch\n*** Update File: src/repeated.ts\n@@\n-same\n+new\n*** End Patch",
        )
    assert files["src/repeated.ts"] == "same\nsame\n"


def test_a_hint_picks_the_first_match_after_it() -> None:
    files = {**BASE, "src/repeated.ts": "same\nsame\n"}
    result = apply_source_patch(
        files,
        "*** Begin Patch\n*** Update File: src/repeated.ts\n@@ same\n-same\n+new\n*** End Patch",
    )
    assert result.files["src/repeated.ts"] == "same\nnew\n"


def test_rejects_stale_hunk_without_mutating_input() -> None:
    files = {**BASE, "src/repeated.ts": "same\nsame\n"}
    with pytest.raises(SourcePatchError, match="cleanly"):
        apply_source_patch(
            files,
            "*** Begin Patch\n*** Update File: src/repeated.ts\n@@\n-gone\n+new\n*** End Patch",
        )
    assert files["src/repeated.ts"] == "same\nsame\n"


def test_rejects_partial_multi_file_patch() -> None:
    with pytest.raises(SourcePatchError, match="file not found"):
        apply_source_patch(
            BASE,
            """*** Begin Patch
*** Add File: src/created.ts
+created
*** Update File: src/missing.ts
@@
-old
+new
*** End Patch""",
        )


def test_blank_hunk_lines_are_context_not_syntax_errors() -> None:
    """Real TSX is full of blank lines; requiring a leading space on each of
    them made almost every honest patch unapplicable."""

    files = {
        **BASE,
        "src/Panel.tsx": (
            "import { useState } from 'react';\n"
            "\n"
            "export function Panel() {\n"
            "  const [open, setOpen] = useState(false);\n"
            "\n"
            "  return <div>{open ? 'open' : 'shut'}</div>;\n"
            "}\n"
        ),
    }
    result = apply_source_patch(
        files,
        """*** Begin Patch
*** Update File: src/Panel.tsx
@@ export function Panel
   const [open, setOpen] = useState(false);

-  return <div>{open ? 'open' : 'shut'}</div>;
+  return <button onClick={() => setOpen(!open)}>{open ? 'open' : 'shut'}</button>;
 }
*** End Patch""",
    )
    assert "<button onClick=" in result.files["src/Panel.tsx"]
    assert result.files["src/Panel.tsx"].startswith("import { useState } from 'react';\n\n")


def test_matches_through_whitespace_and_unicode_punctuation_drift() -> None:
    files = {
        **BASE,
        "src/copy.ts": "export const label = ‘Hello’;   \n",
    }
    result = apply_source_patch(
        files,
        # ASCII quotes, and no trailing whitespace, against a line that has both.
        "*** Begin Patch\n*** Update File: src/copy.ts\n@@\n"
        "-export const label = 'Hello';\n"
        "+export const label = 'Goodbye';\n"
        "*** End Patch",
    )
    assert result.files["src/copy.ts"] == "export const label = 'Goodbye';\n"


def test_consecutive_context_markers_narrow_the_search() -> None:
    files = {
        **BASE,
        "src/dup.ts": (
            "export function first() {\n"
            "  return 1;\n"
            "}\n"
            "\n"
            "export function second() {\n"
            "  return 1;\n"
            "}\n"
        ),
    }
    result = apply_source_patch(
        files,
        "*** Begin Patch\n*** Update File: src/dup.ts\n"
        "@@ export function second\n"
        "-  return 1;\n"
        "+  return 2;\n"
        "*** End Patch",
    )
    assert result.files["src/dup.ts"].endswith("export function second() {\n  return 2;\n}\n")
    assert result.files["src/dup.ts"].startswith("export function first() {\n  return 1;\n}\n")


def test_end_of_file_marker_anchors_to_the_tail() -> None:
    files = {**BASE, "src/tail.ts": "const x = 1;\nexport {};\nconst y = 2;\nexport {};\n"}
    result = apply_source_patch(
        files,
        "*** Begin Patch\n*** Update File: src/tail.ts\n@@\n"
        "-export {};\n"
        "+export default null;\n"
        "*** End of File\n"
        "*** End Patch",
    )
    assert result.files["src/tail.ts"] == (
        "const x = 1;\nexport {};\nconst y = 2;\nexport default null;\n"
    )


def test_applies_several_hunks_to_one_file_in_order() -> None:
    files = {**BASE, "src/multi.ts": "const a = 1;\nconst b = 2;\nconst c = 3;\n"}
    result = apply_source_patch(
        files,
        "*** Begin Patch\n*** Update File: src/multi.ts\n"
        "@@\n-const a = 1;\n+const a = 10;\n"
        "@@\n-const c = 3;\n+const c = 30;\n"
        "*** End Patch",
    )
    assert result.files["src/multi.ts"] == "const a = 10;\nconst b = 2;\nconst c = 30;\n"


def test_accepts_a_fenced_or_heredoc_wrapped_envelope() -> None:
    body = (
        "*** Begin Patch\n*** Update File: src/App.tsx\n@@\n"
        "-  return <main>Old</main>;\n+  return <main>New</main>;\n*** End Patch"
    )
    for wrapped in (f"```patch\n{body}\n```", f"<<'EOF'\n{body}\nEOF"):
        result = apply_source_patch(BASE, wrapped)
        assert "<main>New</main>" in result.files["src/App.tsx"]


def test_added_files_keep_their_blank_lines() -> None:
    result = apply_source_patch(
        BASE,
        "*** Begin Patch\n*** Add File: src/components/Card.tsx\n"
        "+export function Card() {\n"
        "+  return <div />;\n"
        "+}\n"
        "\n"
        "+export default Card;\n"
        "*** End Patch",
    )
    assert result.files["src/components/Card.tsx"] == (
        "export function Card() {\n  return <div />;\n}\n\nexport default Card;\n"
    )


def test_reports_the_offending_line_number() -> None:
    with pytest.raises(SourcePatchError, match="line 4"):
        apply_source_patch(
            BASE,
            "*** Begin Patch\n*** Update File: src/App.tsx\n@@\nnot a hunk line\n*** End Patch",
        )


def test_preserves_missing_final_newline() -> None:
    result = apply_source_patch(
        {**BASE, "src/value.ts": "const value = 1;"},
        """*** Begin Patch
*** Update File: src/value.ts
@@
-const value = 1;
+const value = 2;
*** End of File
*** End Patch""",
    )
    assert result.files["src/value.ts"] == "const value = 2;"


def test_extracts_a_component_out_of_the_real_default_scaffold() -> None:
    """The scenario that used to force whole-file rewrites.

    Every new workspace starts from this exact scaffold, so a patch that
    extracts a component out of it is the most common edit the agent makes.
    It exercises blank-line context, an @@ hint, a multi-line replacement, and
    a new file in a new directory in one envelope.
    """

    from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES

    result = apply_source_patch(
        DEFAULT_SOURCE_FILES,
        """*** Begin Patch
*** Add File: src/components/EntityRow.tsx
+type EntityRowProps = {
+  name: string;
+  kind: string;
+};
+
+export function EntityRow({ name, kind }: EntityRowProps) {
+  return (
+    <li>
+      <strong>{name}</strong>
+      <span>{kind}</span>
+    </li>
+  );
+}
*** Update File: src/App.tsx
@@
 import { useEffect, useState } from 'react';
 import { listEntities, listEntityTypes } from '@lodge/sdk';
+import { EntityRow } from './components/EntityRow';
@@ entities.map
-          <li className="flex min-h-9 items-center justify-between gap-3 px-1" key={entity.id}>
-            <strong className="min-w-0 truncate font-medium">
-              {entity.canonical_name ?? entity.id}
-            </strong>
-            <span className="shrink-0 text-xs text-muted-foreground">
-              {entity.entity_type ?? 'Entity'}
-            </span>
-          </li>
+          <EntityRow
+            key={entity.id}
+            name={entity.canonical_name ?? entity.id}
+            kind={entity.entity_type ?? 'Entity'}
+          />
*** End Patch""",
    )

    app_source = result.files["src/App.tsx"]
    assert "import { EntityRow } from './components/EntityRow';" in app_source
    assert "<EntityRow" in app_source
    assert "<strong>{entity.canonical_name" not in app_source
    # The untouched parts of the file keep their original formatting.
    assert (
        "  if (loading) return <main className={shell}>Loading project data…</main>;" in app_source
    )
    assert result.files["src/components/EntityRow.tsx"].startswith("type EntityRowProps = {\n")
    assert result.changed_paths == ("src/components/EntityRow.tsx", "src/App.tsx")
