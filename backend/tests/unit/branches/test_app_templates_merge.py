"""Three-way merge of an installed app's source with a new template version."""

from __future__ import annotations

import pytest

from backend.modules.app_templates.app_merge import FileResolution, merge_app, resolve_app
from backend.modules.app_templates.errors import AppTemplateError
from backend.modules.app_templates.text_merge import TextMerge, merge_text

BASE = "one\ntwo\nthree\nfour\nfive\n"


def app(files: dict[str, str], deps: dict[str, str] | None = None, dirs: list[str] | None = None):
    return {"source_files": files, "dependencies": deps or {}, "source_directories": dirs or []}


def test_edits_to_different_lines_merge_cleanly() -> None:
    merged = merge_text(
        BASE,
        "ONE\ntwo\nthree\nfour\nfive\n",
        "one\ntwo\nthree\nfour\nFIVE\n",
        theirs_label="template v2",
    )
    assert merged.conflicts == 0
    assert merged.text == "ONE\ntwo\nthree\nfour\nFIVE\n"


def test_the_same_edit_on_both_sides_is_not_a_conflict() -> None:
    same = "one\nTWO\nthree\nfour\nfive\n"
    merged = merge_text(BASE, same, same, theirs_label="template v2")
    assert (merged.conflicts, merged.text) == (0, same)


def test_overlapping_edits_conflict_with_markers() -> None:
    merged = merge_text(
        BASE,
        "one\nmine\nthree\nfour\nfive\n",
        "one\ntheirs\nthree\nfour\nfive\n",
        theirs_label="template v2",
    )
    assert merged.conflicts == 1
    assert merged.text == (
        "one\n<<<<<<< yours\nmine\n=======\ntheirs\n>>>>>>> template v2\nthree\nfour\nfive\n"
    )


def test_a_conflict_at_an_unterminated_last_line_keeps_markers_on_their_own_lines() -> None:
    merged = merge_text("a\nb", "a\nmine", "a\ntheirs", theirs_label="t")
    assert merged.text == "a\n<<<<<<< yours\nmine\n=======\ntheirs\n>>>>>>> t\n"


def test_insertions_on_both_sides_at_different_places_merge() -> None:
    merged = merge_text(
        BASE,
        "zero\none\ntwo\nthree\nfour\nfive\n",
        "one\ntwo\nthree\nfour\nfive\nsix\n",
        theirs_label="t",
    )
    assert (merged.conflicts, merged.text) == (0, "zero\none\ntwo\nthree\nfour\nfive\nsix\n")


def test_each_file_takes_the_side_that_changed_it() -> None:
    base = app({"kept.ts": "a\n", "mine.ts": "a\n", "theirs.ts": "a\n", "gone.ts": "a\n"})
    ours = app({"kept.ts": "a\n", "mine.ts": "mine\n", "theirs.ts": "a\n", "gone.ts": "a\n"})
    theirs = app({"kept.ts": "a\n", "mine.ts": "a\n", "theirs.ts": "new\n", "new.ts": "n\n"})
    merge = merge_app(base, ours, theirs, theirs_label="t")
    assert {change.path: (change.status, change.result) for change in merge.files} == {
        "theirs.ts": ("updated", "new\n"),
        "new.ts": ("added", "n\n"),
        "gone.ts": ("removed", None),
    }
    resolved = resolve_app(merge, ours, files={}, dependencies={})
    assert resolved["source_files"] == {
        "kept.ts": "a\n",
        "mine.ts": "mine\n",
        "theirs.ts": "new\n",
        "new.ts": "n\n",
    }


@pytest.mark.parametrize(
    ("base", "ours", "theirs", "kind"),
    [
        ({"f": "a\n"}, {}, {"f": "b\n"}, "you_deleted"),
        ({"f": "a\n"}, {"f": "b\n"}, {}, "template_deleted"),
        ({}, {"f": "mine\n"}, {"f": "theirs\n"}, "both_added"),
        ({"f": "a\n"}, {"f": "mine\n"}, {"f": "theirs\n"}, "both_changed"),
    ],
)
def test_changes_from_both_sides_to_one_file_conflict(
    base: dict[str, str], ours: dict[str, str], theirs: dict[str, str], kind: str
) -> None:
    (change,) = merge_app(app(base), app(ours), app(theirs), theirs_label="t").files
    assert (change.status, change.conflict) == ("conflict", kind)


def test_an_unknown_base_makes_every_differing_shared_file_a_conflict() -> None:
    """An install from before versioning has no recorded base; nothing is overwritten."""
    merge = merge_app(
        app({}),
        app({"same.ts": "x\n", "edited.ts": "mine\n", "own.ts": "o\n"}),
        app({"same.ts": "x\n", "edited.ts": "theirs\n", "added.ts": "n\n"}),
        theirs_label="t",
    )
    assert {change.path: change.status for change in merge.files} == {
        "edited.ts": "conflict",
        "added.ts": "added",
    }


def test_conflicts_need_an_answer_without_markers_before_anything_resolves() -> None:
    ours = app({"f": "mine\n"}, {"react": "18.0.0"})
    merge = merge_app(
        app({"f": "a\n"}, {"react": "17.0.0"}),
        ours,
        app({"f": "theirs\n"}, {"react": "18.2.0"}),
        theirs_label="t",
    )
    with pytest.raises(AppTemplateError) as missing:
        resolve_app(merge, ours, files={}, dependencies={})
    assert "Resolve the conflict in f." in str(missing.value)
    assert "package react" in str(missing.value)
    (conflict,) = merge.file_conflicts()
    with pytest.raises(AppTemplateError, match="still has conflict markers"):
        resolve_app(
            merge,
            ours,
            files={"f": FileResolution(conflict.result)},
            dependencies={"react": "yours"},
        )
    resolved = resolve_app(
        merge, ours, files={"f": FileResolution("both\n")}, dependencies={"react": "template"}
    )
    assert resolved["source_files"] == {"f": "both\n"}
    assert resolved["dependencies"] == {"react": "18.2.0"}


def test_a_conflicted_file_can_be_resolved_by_deleting_it() -> None:
    ours = app({"f": "mine\n"})
    merge = merge_app(app({"f": "a\n"}), ours, app({}), theirs_label="t")
    resolved = resolve_app(merge, ours, files={"f": FileResolution(None)}, dependencies={})
    assert resolved["source_files"] == {}


def test_directories_merge_as_sets() -> None:
    merge = merge_app(
        app({}, dirs=["src", "old"]),
        app({}, dirs=["src", "old", "mine"]),
        app({}, dirs=["src", "new"]),
        theirs_label="t",
    )
    assert merge.source_directories == ["mine", "new", "src"]


def test_a_line_separator_inside_a_string_literal_stays_on_its_line() -> None:
    # ``str.splitlines`` would break at U+2028 and shift every region below it.
    base = "const a = 'x y';\nconst b = 1;\n"
    ours = "const a = 'x y';\nconst b = 2;\n"
    theirs = "// header\nconst a = 'x y';\nconst b = 1;\n"

    merged = merge_text(base, ours, theirs, theirs_label="template v2")

    assert merged == TextMerge("// header\nconst a = 'x y';\nconst b = 2;\n", 0)
