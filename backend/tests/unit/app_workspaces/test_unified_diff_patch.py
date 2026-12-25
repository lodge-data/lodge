"""Standard unified diffs apply through the same ``patch`` field as the envelope.

Models write ``git diff`` output naturally. When the field accepted only the
``*** Begin Patch`` envelope, an external agent's diff failed and it fell back
to re-uploading every file of the app.
"""

from __future__ import annotations

import difflib

import pytest

from backend.modules.app_workspaces.source_patch import (
    SourcePatchError,
    apply_source_patch,
)

_BIG = "".join(f"export const v{i} = {i};\n" for i in range(400))
FILES = {
    "src/main.tsx": "import App from './App';\n",
    "src/App.tsx": (
        "import { useState } from 'react';\n"
        "\n"
        "export default function App() {\n"
        "  const [count, setCount] = useState(0);\n"
        "  return <main>Old</main>;\n"
        "}\n"
    ),
    "src/big.ts": _BIG,
    "src/styles.css": "body {\n  margin: 0;\n}\n",
    "src/unused.ts": "export const dead = true;\n",
}


def _untouched(result: dict[str, str], *changed: str) -> dict[str, str]:
    return {path: text for path, text in result.items() if path not in changed}


def test_git_diff_updates_one_line_and_leaves_every_other_byte_identical() -> None:
    patch = """diff --git a/src/big.ts b/src/big.ts
index 3b18e51..a9c2f3d 100644
--- a/src/big.ts
+++ b/src/big.ts
@@ -199,7 +199,7 @@ export const v197 = 197;
 export const v198 = 198;
 export const v199 = 199;
 export const v200 = 200;
-export const v201 = 201;
+export const v201 = 'changed';
 export const v202 = 202;
 export const v203 = 203;
 export const v204 = 204;
"""
    result = apply_source_patch(FILES, patch)

    assert result.files["src/big.ts"] == _BIG.replace("v201 = 201;", "v201 = 'changed';")
    assert _untouched(result.files, "src/big.ts") == _untouched(FILES, "src/big.ts")
    assert result.changed_paths == ("src/big.ts",)


def test_plain_unified_diff_without_prefixes_applies() -> None:
    new_app = FILES["src/App.tsx"].replace("<main>Old</main>", "<main>New</main>")
    patch = "".join(
        difflib.unified_diff(
            FILES["src/App.tsx"].splitlines(keepends=True),
            new_app.splitlines(keepends=True),
            fromfile="src/App.tsx",
            tofile="src/App.tsx",
        )
    )
    assert patch.startswith("--- src/App.tsx\n+++ src/App.tsx\n@@ ")

    result = apply_source_patch(FILES, patch)

    assert result.files["src/App.tsx"] == new_app
    assert _untouched(result.files, "src/App.tsx") == _untouched(FILES, "src/App.tsx")


def test_git_diff_adds_and_deletes_files_and_spans_several_files() -> None:
    patch = """```diff
diff --git a/src/components/Totals.tsx b/src/components/Totals.tsx
new file mode 100644
index 0000000..e69de29
--- /dev/null
+++ b/src/components/Totals.tsx
@@ -0,0 +1,3 @@
+export function Totals() {
+  return <section />;
+}

diff --git a/src/unused.ts b/src/unused.ts
deleted file mode 100644
index 1111111..0000000
--- a/src/unused.ts
+++ /dev/null
@@ -1 +0,0 @@
-export const dead = true;

diff --git a/src/App.tsx b/src/App.tsx
--- a/src/App.tsx
+++ b/src/App.tsx
@@ -1,2 +1,3 @@
 import { useState } from 'react';
+import { Totals } from './components/Totals';

```"""
    result = apply_source_patch(FILES, patch)

    assert result.files["src/components/Totals.tsx"] == (
        "export function Totals() {\n  return <section />;\n}\n"
    )
    assert "src/unused.ts" not in result.files
    assert result.files["src/App.tsx"].startswith(
        "import { useState } from 'react';\nimport { Totals } from './components/Totals';\n\n"
    )
    assert _untouched(result.files, "src/App.tsx", "src/components/Totals.tsx") == _untouched(
        FILES, "src/App.tsx", "src/unused.ts"
    )
    assert result.changed_paths == ("src/components/Totals.tsx", "src/unused.ts", "src/App.tsx")


def test_git_rename_moves_the_file() -> None:
    patch = """diff --git a/src/styles.css b/src/theme.css
similarity index 80%
rename from src/styles.css
rename to src/theme.css
--- a/src/styles.css
+++ b/src/theme.css
@@ -1,3 +1,3 @@
 body {
-  margin: 0;
+  margin: 4px;
 }
"""
    result = apply_source_patch(FILES, patch)

    assert "src/styles.css" not in result.files
    assert result.files["src/theme.css"] == "body {\n  margin: 4px;\n}\n"


def test_wrong_line_numbers_still_apply_by_context() -> None:
    patch = """--- a/src/App.tsx
+++ b/src/App.tsx
@@ -40,3 +40,3 @@
   const [count, setCount] = useState(0);
-  return <main>Old</main>;
+  return <main>{count}</main>;
 }
"""
    result = apply_source_patch(FILES, patch)

    assert "  return <main>{count}</main>;\n" in result.files["src/App.tsx"]


def test_repeated_context_uses_the_header_line_number_to_choose() -> None:
    files = {**FILES, "src/repeated.ts": "a\nsame\nb\nsame\nc\n"}
    patch = "--- a/src/repeated.ts\n+++ b/src/repeated.ts\n@@ -4 +4 @@\n-same\n+second\n"

    result = apply_source_patch(files, patch)

    assert result.files["src/repeated.ts"] == "a\nsame\nb\nsecond\nc\n"


def test_repeated_context_without_a_line_number_is_rejected_as_ambiguous() -> None:
    files = {**FILES, "src/repeated.ts": "a\nsame\nb\nsame\nc\n"}
    patch = "--- a/src/repeated.ts\n+++ b/src/repeated.ts\n@@\n-same\n+second\n"

    with pytest.raises(SourcePatchError) as raised:
        apply_source_patch(files, patch)

    message = str(raised.value)
    assert "src/repeated.ts" in message
    assert "ambiguous" in message
    assert "lines 2 and 4" in message


def test_missing_newline_markers_are_honoured() -> None:
    files = {**FILES, "src/tail.ts": "one\ntwo"}
    patch = (
        "--- a/src/tail.ts\n+++ b/src/tail.ts\n@@ -1,2 +1,2 @@\n one\n-two\n"
        "\\ No newline at end of file\n+three\n"
    )

    result = apply_source_patch(files, patch)

    assert result.files["src/tail.ts"] == "one\nthree\n"


def test_unfound_section_hint_does_not_block_a_hunk_whose_context_matches() -> None:
    patch = """--- a/src/styles.css
+++ b/src/styles.css
@@ -1,3 +1,3 @@ a hint git never wrote
 body {
-  margin: 0;
+  margin: 2px;
 }
"""
    result = apply_source_patch(FILES, patch)

    assert result.files["src/styles.css"] == "body {\n  margin: 2px;\n}\n"


def test_mismatched_context_names_the_file_and_first_unmatched_line() -> None:
    patch = """--- a/src/App.tsx
+++ b/src/App.tsx
@@ -3,3 +3,3 @@
 export default function App() {
   const [total, setTotal] = useState(0);
-  return <main>Old</main>;
+  return <main>New</main>;
"""
    with pytest.raises(SourcePatchError) as raised:
        apply_source_patch(FILES, patch)

    message = str(raised.value)
    assert "src/App.tsx" in message
    assert "'  const [total, setTotal] = useState(0);'" in message
    assert "the 1 line(s) before it matched" in message


def test_hunk_line_without_a_prefix_is_rejected_with_its_location() -> None:
    patch = """--- a/src/styles.css
+++ b/src/styles.css
@@ -1,3 +1,3 @@
 body {
margin: 0;
+  margin: 2px;
 }
"""
    with pytest.raises(SourcePatchError) as raised:
        apply_source_patch(FILES, patch)

    message = str(raised.value)
    assert "src/styles.css" in message
    assert "patch line 5" in message
    assert "'margin: 0;'" in message


def test_text_in_neither_format_names_both_formats() -> None:
    with pytest.raises(SourcePatchError) as raised:
        apply_source_patch(FILES, "change the title to New")

    message = str(raised.value)
    assert "neither a unified diff" in message
    assert "'*** Begin Patch'" in message


def test_delete_of_the_entry_file_and_traversal_are_rejected() -> None:
    entry = "--- a/src/main.tsx\n+++ /dev/null\n@@ -1 +0,0 @@\n-import App from './App';\n"
    with pytest.raises(SourcePatchError, match="required entry"):
        apply_source_patch(FILES, entry)
    escape = "--- /dev/null\n+++ b/../escape.ts\n@@ -0,0 +1 @@\n+bad\n"
    with pytest.raises(SourcePatchError, match="normalized and relative"):
        apply_source_patch(FILES, escape)


def test_a_failing_file_leaves_the_input_untouched() -> None:
    files = dict(FILES)
    patch = (
        "--- /dev/null\n+++ b/src/created.ts\n@@ -0,0 +1 @@\n+created\n"
        "--- a/src/missing.ts\n+++ b/src/missing.ts\n@@ -1 +1 @@\n-old\n+new\n"
    )
    with pytest.raises(SourcePatchError, match="file not found: src/missing.ts"):
        apply_source_patch(files, patch)
    assert files == FILES


def test_the_envelope_grammar_still_applies() -> None:
    result = apply_source_patch(
        FILES,
        "*** Begin Patch\n*** Update File: src/App.tsx\n@@\n-  return <main>Old</main>;\n"
        "+  return <main>New</main>;\n*** End Patch",
    )
    assert "<main>New</main>" in result.files["src/App.tsx"]


def test_line_separator_characters_inside_untouched_lines_survive() -> None:
    """U+2028 is legal inside a JavaScript string; treating it as a line break
    rewrote bytes the patch never named."""

    files = {**FILES, "src/sep.ts": "export const s = 'a b';\nexport const n = 1;\n"}
    patch = (
        "--- a/src/sep.ts\n+++ b/src/sep.ts\n@@ -2 +2 @@\n"
        "-export const n = 1;\n+export const n = 2;\n"
    )

    result = apply_source_patch(files, patch)

    assert result.files["src/sep.ts"] == "export const s = 'a b';\nexport const n = 2;\n"


def test_hunk_header_with_an_absurd_line_number_is_a_patch_error() -> None:
    patch = f"--- a/src/styles.css\n+++ b/src/styles.css\n@@ -{'9' * 5000} +1 @@\n-x\n+y\n"

    with pytest.raises(SourcePatchError, match="not preceded by|invalid hunk|hunk"):
        apply_source_patch(FILES, patch)
