from types import SimpleNamespace

import pytest

from backend.core.agent.app_workspace.code_search import grep_workspace, list_tree


def test_code_search_lists_complete_tree_and_returns_line_matches() -> None:
    workspace = SimpleNamespace(
        source_directories=["src/components", "src"],
        source_files={
            "src/main.tsx": "import App from './App';\nrender(<App />);\n",
            "src/App.tsx": "export default function App() {\n  return <main>Athletes</main>;\n}\n",
        },
    )

    assert list_tree(workspace) == [
        {"path": "src", "kind": "directory"},
        {"path": "src/App.tsx", "kind": "file"},
        {"path": "src/components", "kind": "directory"},
        {"path": "src/main.tsx", "kind": "file"},
    ]
    matches = grep_workspace(workspace, pattern="athletes", path_pattern=r"App\.tsx$")
    assert [(match.path, match.line_number, match.line) for match in matches] == [
        ("src/App.tsx", 2, "  return <main>Athletes</main>;"),
    ]


def test_code_search_bounds_pathological_regular_expressions() -> None:
    workspace = SimpleNamespace(
        source_directories=["src"],
        source_files={"src/main.tsx": "a" * 100_000 + "!"},
    )

    with pytest.raises(ValueError, match="time limit"):
        grep_workspace(workspace, pattern=r"(a+)+$")
