"""The diff is what an operator reads to see what the agent did to their app."""

from __future__ import annotations

from backend.modules.app_workspaces.source_diff import (
    CONTEXT_LINES,
    diff_source_trees,
    summarize_diff,
)


def _lines(diff: dict, path: str) -> list[tuple[str, str]]:
    entry = next(item for item in diff["files"] if item["path"] == path)
    return [
        (line["kind"], line["text"]) for hunk in entry["hunks"] for line in hunk["lines"]
    ]


def test_a_changed_line_appears_as_a_removal_and_an_addition_with_context() -> None:
    before = {"src/App.tsx": "one\ntwo\nthree\nfour\nfive\n"}
    after = {"src/App.tsx": "one\ntwo\nCHANGED\nfour\nfive\n"}

    diff = diff_source_trees(before, after)

    assert diff["added"] == 1
    assert diff["removed"] == 1
    assert diff["file_count"] == 1
    assert _lines(diff, "src/App.tsx") == [
        ("context", "one"),
        ("context", "two"),
        ("remove", "three"),
        ("add", "CHANGED"),
        ("context", "four"),
        ("context", "five"),
    ]


def test_line_numbers_track_each_side_independently() -> None:
    """A rendered diff is unreadable without them, and they are the easiest
    thing to get subtly wrong: an addition has no line on the old side."""

    before = {"a.ts": "keep\ndrop\nkeep2\n"}
    after = {"a.ts": "keep\nadd1\nadd2\nkeep2\n"}

    entry = next(item for item in diff_source_trees(before, after)["files"])
    numbered = [
        (line["kind"], line["old"], line["new"])
        for hunk in entry["hunks"]
        for line in hunk["lines"]
    ]

    assert numbered == [
        ("context", 1, 1),
        ("remove", 2, None),
        ("add", None, 2),
        ("add", None, 3),
        ("context", 3, 4),
    ]


def test_an_added_and_a_removed_file_are_distinguished_from_an_edit() -> None:
    diff = diff_source_trees(
        {"gone.ts": "a\n", "same.ts": "x\n", "edit.ts": "one\n"},
        {"new.ts": "b\n", "same.ts": "x\n", "edit.ts": "two\n"},
    )

    statuses = {item["path"]: item["status"] for item in diff["files"]}
    assert statuses == {"gone.ts": "removed", "new.ts": "added", "edit.ts": "modified"}
    assert "same.ts" not in statuses, "an untouched file must not appear at all"


def test_an_unchanged_tree_produces_nothing_to_show() -> None:
    """A write that changed no contents must not render an empty diff panel."""

    diff = diff_source_trees({"a.ts": "same\n"}, {"a.ts": "same\n"})

    assert diff["files"] == []
    assert diff["file_count"] == 0
    assert summarize_diff(diff) == "No file contents changed."


def test_a_trailing_newline_is_not_reported_as_a_changed_line() -> None:
    """splitlines vs split("\\n") is the classic bug here: the wrong one shows
    every file gaining a blank last line the moment anything else changes."""

    diff = diff_source_trees({"a.ts": "one\ntwo\n"}, {"a.ts": "one\nTWO\n"})

    assert diff["added"] == 1
    assert diff["removed"] == 1


def test_distant_changes_become_separate_hunks() -> None:
    before = {"a.ts": "\n".join(f"line{i}" for i in range(40)) + "\n"}
    lines = [f"line{i}" for i in range(40)]
    lines[2] = "EARLY"
    lines[35] = "LATE"
    after = {"a.ts": "\n".join(lines) + "\n"}

    entry = diff_source_trees(before, after)["files"][0]

    assert len(entry["hunks"]) == 2, "unrelated changes must not be joined by 30 lines"
    for hunk in entry["hunks"]:
        assert len(hunk["lines"]) <= 2 * CONTEXT_LINES + 2


def test_a_minified_file_reports_counts_without_an_unreadable_body() -> None:
    before = {"bundle.js": "var a=1;" * 900}
    after = {"bundle.js": "var a=2;" * 900}

    entry = diff_source_trees(before, after)["files"][0]

    assert entry["hunks"] == []
    assert "no line structure" in entry["body_omitted"]
    assert entry["added"] == 1 and entry["removed"] == 1


def test_a_line_budget_truncates_the_body_but_never_the_counts() -> None:
    """Silently showing fewer changes than happened would misreport the edit.
    The body may be cut; the totals may not."""

    before = {"a.ts": "\n".join(f"old{i}" for i in range(500)) + "\n"}
    after = {"a.ts": "\n".join(f"new{i}" for i in range(500)) + "\n"}

    diff = diff_source_trees(before, after, max_lines=50)
    entry = diff["files"][0]

    rendered = sum(len(hunk["lines"]) for hunk in entry["hunks"])
    assert rendered <= 50
    assert diff["added"] == 500, "the real total must survive truncation"
    assert diff["removed"] == 500
    assert diff["truncated"] is True
    assert entry["body_omitted"]


def test_a_file_budget_still_counts_the_files_it_does_not_render() -> None:
    before = {f"f{i}.ts": "a\n" for i in range(10)}
    after = {f"f{i}.ts": "b\n" for i in range(10)}

    diff = diff_source_trees(before, after, max_files=3)

    assert len(diff["files"]) == 3
    assert diff["file_count"] == 10, "the count is of what changed, not what rendered"
    assert diff["files_omitted"] == 7
    assert diff["added"] == 10


def test_the_model_summary_is_one_line_of_counts() -> None:
    """This replaces the model's whole copy of the result, so it has to carry
    the facts without carrying the diff."""

    diff = diff_source_trees(
        {"a.ts": "one\n", "b.ts": "x\n"},
        {"a.ts": "two\n", "b.ts": "y\n"},
    )

    assert summarize_diff(diff) == "2 files changed, 2 insertions(+), 2 deletions(-)"
    assert "\n" not in summarize_diff(diff)


def test_a_single_file_is_not_pluralized() -> None:
    diff = diff_source_trees({"a.ts": "one\n"}, {"a.ts": "two\n"})

    assert summarize_diff(diff).startswith("1 file changed")


def test_changes_a_few_lines_apart_do_not_duplicate_the_lines_between_them() -> None:
    """Taking trailing context and leading context out of the same run of
    unchanged lines rendered those lines twice, with a boundary marker between
    them claiming code had been skipped. The operator was shown code their
    file does not contain."""

    original = [f"line{index}" for index in range(12)]
    edited = list(original)
    edited[3] = "FIRST"
    edited[8] = "SECOND"  # exactly four unchanged lines between the two edits

    entry = diff_source_trees(
        {"a.ts": "\n".join(original) + "\n"},
        {"a.ts": "\n".join(edited) + "\n"},
    )["files"][0]

    rendered = [line["text"] for hunk in entry["hunks"] for line in hunk["lines"]]
    assert len(rendered) == len(set(rendered)), f"a line was rendered twice: {rendered}"
    assert len(entry["hunks"]) == 1, "overlapping context windows must be one hunk"


def test_a_replacement_is_never_split_into_a_bare_deletion_by_the_budget() -> None:
    """Spending the last of the budget between a removal and the addition that
    replaced it would render an edit as a deletion. That is not a smaller
    truth, it is a different one."""

    original = "\n".join(f"line{index}" for index in range(60)) + "\n"
    edited = original.replace("line10", "CHANGED10").replace("line30", "CHANGED30")

    for budget in range(1, 40):
        entry = diff_source_trees({"a.ts": original}, {"a.ts": edited}, max_lines=budget)[
            "files"
        ][0]
        for hunk in entry["hunks"]:
            kinds = [line["kind"] for line in hunk["lines"]]
            assert kinds.count("remove") == kinds.count("add"), (
                f"budget {budget} split a replacement: {kinds}"
            )


def test_the_budget_never_emits_a_hunk_with_nothing_in_it() -> None:
    """An empty hunk renders as a boundary marker over unremarkable code."""

    original = "\n".join(f"line{index}" for index in range(120)) + "\n"
    edited = original
    for index in (10, 30, 50, 70, 90):
        edited = edited.replace(f"line{index}\n", f"CHANGED{index}\n")

    entry = diff_source_trees({"a.ts": original}, {"a.ts": edited}, max_lines=12)["files"][0]

    for hunk in entry["hunks"]:
        assert hunk["lines"], "a hunk with no lines must not be emitted"
        assert any(line["kind"] != "context" for line in hunk["lines"]), (
            "a hunk of pure context is context around nothing"
        )


def test_a_trailing_newline_only_change_explains_itself() -> None:
    """The tree comparison says the file changed, but no line did. Without a
    note the operator expands a file the header called changed and finds an
    empty panel."""

    entry = diff_source_trees({"a.ts": "one\ntwo"}, {"a.ts": "one\ntwo\n"})["files"][0]

    assert entry["added"] == 0 and entry["removed"] == 0
    assert "line endings" in entry["body_omitted"]


def test_an_exotic_line_separator_does_not_shift_the_line_numbers() -> None:
    """splitlines() breaks on form feed and \\u2028 among others, both legal
    inside a JavaScript string. Every line below one would be numbered off by
    one from what the editor shows."""

    before = {"a.ts": 'const a = " ";\nconst b = 1;\n'}
    after = {"a.ts": 'const a = " ";\nconst b = 2;\n'}

    entry = diff_source_trees(before, after)["files"][0]
    changed = [
        line for hunk in entry["hunks"] for line in hunk["lines"] if line["kind"] == "add"
    ]

    assert changed[0]["new"] == 2, "the edited line is line 2 in the editor"


def test_withheld_and_rendered_files_are_counted_by_the_same_pass() -> None:
    """A file past the budget reports counts from a different code path than
    the files that render. They have to agree."""

    before = {f"f{index}.ts": "one\ntwo\nthree\n" for index in range(6)}
    after = {f"f{index}.ts": "one\nTWO\nthree\nfour\n" for index in range(6)}

    rendered_all = diff_source_trees(before, after)
    mostly_withheld = diff_source_trees(before, after, max_files=1)

    assert rendered_all["added"] == mostly_withheld["added"]
    assert rendered_all["removed"] == mostly_withheld["removed"]
