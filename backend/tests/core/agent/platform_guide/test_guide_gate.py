"""The platform guide gate catches every way the guide can drift from Lodge."""

from __future__ import annotations

import copy
import json
import runpy
import shutil
from pathlib import Path

import pytest

from backend.core.agent.platform_guide.model import (
    GUIDE_DIR,
    build_guide,
    load_guide,
    structural_problems,
)

REPO_ROOT = Path(__file__).resolve().parents[5]
GATE = runpy.run_path(str(REPO_ROOT / "scripts/check-platform-guide.py"))


@pytest.fixture
def guide_dir(tmp_path: Path) -> Path:
    target = tmp_path / "guide"
    shutil.copytree(GUIDE_DIR, target)
    return target


def _edit_guide(guide_dir: Path, change) -> None:
    path = guide_dir / "guide.json"
    raw = json.loads(path.read_text())
    change(raw)
    path.write_text(json.dumps(raw))


def test_the_committed_guide_matches_the_product() -> None:
    raw = GATE["read_raw"]()

    assert GATE["check"](raw, build_guide(raw)) == []


def test_a_rule_without_an_eval_case_is_rejected(guide_dir: Path) -> None:
    evals = json.loads((guide_dir / "evals.json").read_text())
    evals["cases"] = [c for c in evals["cases"] if "changes.review-on-branches" not in c["rules"]]
    (guide_dir / "evals.json").write_text(json.dumps(evals))

    problems = structural_problems(load_guide(guide_dir))

    assert "rule changes.review-on-branches: no eval case exercises it" in problems


def test_a_detector_that_misses_its_violating_example_is_rejected(guide_dir: Path) -> None:
    def weaken(raw: dict) -> None:
        rule = next(r for r in raw["rules"] if r["id"] == "apps.chat-is-built-in")
        rule["detect"]["tool_input_patterns"] = ["api\\.openai\\.com"]

    _edit_guide(guide_dir, weaken)

    problems = structural_problems(load_guide(guide_dir))

    assert any("no pattern matches violating example" in p for p in problems)


def test_a_detector_that_fires_on_compliant_text_is_rejected(guide_dir: Path) -> None:
    def overreach(raw: dict) -> None:
        rule = next(r for r in raw["rules"] if r["id"] == "apps.chat-is-built-in")
        rule["detect"]["tool_input_patterns"].append("(?i)chat")

    _edit_guide(guide_dir, overreach)

    problems = structural_problems(load_guide(guide_dir))

    assert any("a pattern matches compliant example" in p for p in problems)


def test_a_rule_pointing_at_an_unmapped_page_is_rejected(guide_dir: Path) -> None:
    _edit_guide(guide_dir, lambda raw: raw["rules"][0]["ui"].append("/projects/:projectId/home2"))

    problems = structural_problems(load_guide(guide_dir))

    assert any(
        "ui route '/projects/:projectId/home2' is not in the route map" in p for p in problems
    )


def _route_root(tmp_path: Path, extra_app_route: str | None = None) -> Path:
    root = tmp_path / "repo"
    for relative in GATE["ROUTE_FILES"]:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        text = (REPO_ROOT / relative).read_text()
        if extra_app_route and relative.endswith("App.tsx"):
            text += f'\n<Route path="{extra_app_route}" element={{<Page />}} />\n'
        target.write_text(text)
    return root


def test_a_new_page_without_a_guide_entry_fails(tmp_path: Path) -> None:
    root = _route_root(tmp_path, "/projects/:projectId/insights")

    problems = GATE["route_problems"](load_guide(), root)

    assert problems == ["route /projects/:projectId/insights: missing from guide.json routes"]


def test_a_removed_page_still_in_the_guide_fails(tmp_path: Path, guide_dir: Path) -> None:
    _edit_guide(
        guide_dir,
        lambda raw: raw["routes"].append(
            {
                "path": "/projects/:projectId/old",
                "name": "Old",
                "audience": "member",
                "purpose": "x",
            }
        ),
    )

    problems = GATE["route_problems"](load_guide(guide_dir), _route_root(tmp_path))

    assert problems == [
        "route /projects/:projectId/old: in guide.json but Lodge renders no such route"
    ]


def test_a_route_path_built_at_runtime_fails(tmp_path: Path) -> None:
    root = _route_root(tmp_path)
    app = root / "frontend/src/App.tsx"
    app.write_text(app.read_text() + "\n<Route path={dynamicPath} element={<Page />} />\n")

    problems = GATE["route_problems"](load_guide(), root)

    assert (
        "frontend/src/App.tsx: every route path must be a string literal so agents can map it"
        in problems
    )


def test_changed_product_code_requires_a_new_review(tmp_path: Path) -> None:
    raw = json.loads((GUIDE_DIR / "guide.json").read_text())
    root = tmp_path / "repo"
    for item in GATE["reviewed_items"](raw).values():
        for relative in item["sources"]:
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / relative, root / relative)
    assert GATE["review_problems"](raw, root) == []
    sidebar = root / "frontend/src/components/layout/Sidebar.tsx"
    sidebar.write_text(sidebar.read_text() + "\n// moved New chat\n")

    problems = GATE["review_problems"](raw, root)

    assert {p.split(":")[0] for p in problems} == {
        "left-sidebar",
        "apps.chat-is-built-in",
        "ui.link-to-the-page",
    }


def test_recording_a_review_requires_the_item_to_exist(guide_dir: Path) -> None:
    with pytest.raises(SystemExit, match="Unknown guide entries"):
        GATE["record"](["no.such-rule"], "checked", REPO_ROOT, guide_dir)


def test_recording_keeps_one_line_per_route(guide_dir: Path) -> None:
    GATE["record"](["routes"], "checked the route table", REPO_ROOT, guide_dir)

    text = (guide_dir / "guide.json").read_text()

    assert '    {"path": "/login", "name": "Sign in"' in text
    assert json.loads(text)["route_review"]["review"]["reason"] == "checked the route table"


def test_orientation_doc_must_name_every_navigation_item(tmp_path: Path) -> None:
    guide = copy.deepcopy(load_guide())
    doc = tmp_path / GATE["HUMAN_ORIENTATION_DOC"]
    doc.parent.mkdir(parents=True)
    doc.write_text(
        (REPO_ROOT / GATE["HUMAN_ORIENTATION_DOC"]).read_text().replace("**Setup**", "Setup")
    )

    assert GATE["doc_problems"](guide, tmp_path) == [
        "docs/getting-started/orientation.md: does not name the 'Setup' navigation item"
    ]


def test_a_stale_generated_skill_fails(tmp_path: Path) -> None:
    stale = tmp_path / "SKILL.md"
    stale.write_text("old map")

    assert GATE["skill_problems"](load_guide(), stale)[0].endswith(
        "out of date; run scripts/check-platform-guide.py --generate"
    )


@pytest.mark.parametrize(
    "doc",
    [
        "docs/connectors/gmail.md",  # outside the docs site's include list
        "docs/auth/data-access.md",  # included by auth/**, then excluded
        "docs/architecture/deep/page.md",  # under an excluded trailing ** folder
    ],
)
def test_a_learning_page_the_docs_site_does_not_publish_fails(doc: str) -> None:
    from backend.core.agent.platform_guide.learning import read_learning

    learning = copy.deepcopy(read_learning())
    learning["howtos"]["items"][0]["doc"] = doc

    assert GATE["unpublished_learning_problems"](learning, REPO_ROOT) == [
        f"learning page {doc} is not published by docs-site/docusaurus.config.ts include/exclude"
    ]


def test_every_committed_learning_page_is_published() -> None:
    from backend.core.agent.platform_guide.learning import read_learning

    assert GATE["unpublished_learning_problems"](read_learning(), REPO_ROOT) == []


@pytest.mark.parametrize(
    "glob, path, matches",
    [
        ("course/**/*.md", "course/01-what-lodge-is.md", True),
        ("course/**/*.md", "course/deep/a.md", True),
        ("architecture/**", "architecture/deep/a.md", True),
        ("agent-*.md", "agent-learnings.md", True),
        ("agent-*.md", "nested/agent-learnings.md", False),
        ("README.md", "admin-panel/README.md", False),
    ],
)
def test_docs_globs_follow_the_docs_site_rules(glob: str, path: str, matches: bool) -> None:
    assert bool(GATE["_glob_regex"](glob).match(path)) is matches


def _learning_with_one_howto(index_text: str, root: Path) -> dict:
    (root / "docs" / "how-tos").mkdir(parents=True)
    (root / "docs" / "how-tos" / "index.md").write_text(index_text, encoding="utf-8")
    (root / "docs" / "gmail.md").write_text('<VideoEmbed src="abc123XYZ00" />', encoding="utf-8")
    return {
        "course": {"lessons": []},
        "howtos": {
            "index": "docs/how-tos/index.md",
            "items": [
                {
                    "title": "How to link your email",
                    "about": "Gmail.",
                    "doc": "docs/gmail.md",
                    "video": "abc123XYZ00",
                }
            ],
        },
    }


def test_how_tos_index_must_list_every_how_to(tmp_path: Path) -> None:
    learning = _learning_with_one_howto("No videos yet.", tmp_path)

    assert GATE["learning_problems"](learning, tmp_path) == [
        "how-tos index docs/how-tos/index.md does not list 'How to link your email' "
        "(video abc123XYZ00)"
    ]


def test_how_tos_index_listing_every_how_to_passes(tmp_path: Path) -> None:
    learning = _learning_with_one_howto(
        "[How to link your email](https://youtu.be/abc123XYZ00)", tmp_path
    )

    assert GATE["learning_problems"](learning, tmp_path) == []
